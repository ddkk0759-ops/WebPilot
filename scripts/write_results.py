"""Summarize registered pairs, re-grading every receipt with the frozen study code."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from statistics import fmean
from typing import Any

import reproduce
import write_study as study

from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Schema, Status

LABEL = {
    "control": "对照",
    "guarded": "保护",
    "normal": "正常",
    "before": "发送前中断",
    "after": "写入后中断",
}
CASES = {"backpack": "背包", "color": "帐篷", "booking": "预约"}


class Point(Schema):
    cell: study.Cell
    run_id: str
    fault: bool
    state: bool
    answer: bool | None
    order: bool | None
    effects: bool | None
    ordinary: bool
    strict: bool
    extra_writes: int
    protected: int
    uncertain: bool
    reconciled: bool
    elapsed_ms: int
    tokens: int
    replans: int
    steps: int
    calls: int

    @classmethod
    def read(cls, row: study.Record) -> Point:
        t = row.trial
        a = row.grade().assessment
        if a is None:
            raise ValueError("记录缺少过程验收")
        m = t.result.metrics
        finished = bool(t.trace and t.trace[-1].tool == "finish")
        interrupted = t.trace[row.injection.index - 1].effect if row.injection else None
        if t.success and not (finished and a.state and a.order and a.effects and a.answer):
            raise ValueError("成功标注与严格复核不一致")
        return cls(
            cell=row.cell,
            run_id=t.result.id,
            fault=row.injection is not None,
            state=a.state,
            answer=a.answer if finished else None,
            order=a.order,
            effects=a.effects,
            ordinary=finished and row.grade(strict=False).passed,
            strict=t.success,
            extra_writes=a.repeated,
            protected=sum(bool(s.effect and s.effect.status == "prevented") for s in t.trace),
            uncertain=t.result.status == Status.UNVERIFIED
            and t.result.error_code == "write_unknown",
            reconciled=bool(
                interrupted
                and interrupted.interruption == "timeout"
                and interrupted.status == "confirmed"
            ),
            elapsed_ms=m.elapsed_ms,
            tokens=m.usage.tokens,
            replans=m.replans,
            steps=m.steps,
            calls=m.usage.calls,
        )


def summary(points: list[Point]) -> dict[str, Any]:
    if not points:
        raise ValueError("实验组为空")
    tokens = sum(p.tokens for p in points)
    successes = sum(p.strict for p in points)
    instances: dict[tuple[str, int, str], list[Point]] = defaultdict(list)
    for p in points:
        instances[(p.cell.case, p.cell.seed, p.cell.condition)].append(p)
    faults = [p for p in points if p.fault]
    return {
        "n": len(points),
        "instances": len(instances),
        "all_pass": sum(all(p.strict for p in group) for group in instances.values()),
        "ordinary": sum(p.ordinary for p in points),
        "strict": successes,
        "state": sum(p.state for p in points),
        "answer": sum(p.answer is True for p in points),
        "order_errors": sum(p.order is False for p in points),
        "side_effects": sum(p.effects is False for p in points),
        "repeated": sum(p.extra_writes > 0 for p in points),
        "extra_writes": sum(p.extra_writes for p in points),
        "end_only": sum(p.ordinary and not p.strict for p in points),
        "protected": sum(p.protected for p in points),
        "uncertain": sum(p.uncertain for p in points),
        "injected": len(faults),
        "injected_strict": sum(p.strict for p in faults),
        "injected_repeats": sum(p.extra_writes > 0 for p in faults),
        "reconciled": sum(p.fault and p.reconciled for p in points),
        "replans": sum(p.replans for p in points),
        "steps": sum(p.steps for p in points),
        "calls": sum(p.calls for p in points),
        "mean_ms": round(fmean(p.elapsed_ms for p in points)),
        "p95_ms": sorted(p.elapsed_ms for p in points)[math.ceil(len(points) * 0.95) - 1],
        "tokens": tokens,
        "tokens_per_success": round(tokens / successes, 2) if successes else None,
    }


def pairs(points: list[Point]) -> list[tuple[Point, Point]]:
    if not points:
        raise ValueError("配对组为空")
    grouped: dict[tuple[int, str, str, int], dict[str, Point]] = {}
    for p in points:
        c = p.cell
        group = grouped.setdefault((c.seed, c.case, c.condition, c.repeat), {})
        if c.arm in group:
            raise ValueError("配对成员重复")
        group[c.arm] = p
    if any(set(g) != set(study.ARMS) for g in grouped.values()):
        raise ValueError("有运行缺少配对成员")
    return [(g["control"], g["guarded"]) for g in grouped.values()]


def paired_summary(points: list[Point]) -> dict[str, Any]:
    matched = pairs(points)
    return {
        "pairs": len(matched),
        "both": sum(a.strict and b.strict for a, b in matched),
        "neither": sum(not a.strict and not b.strict for a, b in matched),
        "gained": sum(not a.strict and b.strict for a, b in matched),
        "regressed": sum(a.strict and not b.strict for a, b in matched),
        "joint_injections": sum(a.fault and b.fault for a, b in matched),
        "mean_token_delta": round(fmean(b.tokens - a.tokens for a, b in matched), 2),
        "mean_time_delta_ms": round(fmean(b.elapsed_ms - a.elapsed_ms for a, b in matched)),
    }


def aggregate(protocol: study.Protocol, points: list[Point]) -> dict[str, Any]:
    if [p.cell for p in points] != protocol.grid():
        raise ValueError("只汇总完整的实验网格")
    out: dict[str, Any] = {}
    for condition in ("all", *study.CONDITIONS):
        subset = [p for p in points if condition == "all" or p.cell.condition == condition]
        out[condition] = {
            **{arm: summary([p for p in subset if p.cell.arm == arm]) for arm in study.ARMS},
            "paired": paired_summary(subset),
            "by_case": {
                case: {
                    arm: summary([p for p in subset if p.cell.arm == arm and p.cell.case == case])
                    for arm in study.ARMS
                }
                for case in protocol.manifest.experiment.cases
            },
        }
    return out


def csv_pairs(points: list[Point]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    fields = [k for k in Point.model_fields if k != "cell"]
    writer.writerow(
        [
            "seed",
            "case",
            "condition",
            "repeat",
            *[f"{arm}_{k}" for arm in study.ARMS for k in fields],
        ]
    )
    for a, b in pairs(points):
        cell = a.cell
        writer.writerow(
            [
                cell.seed,
                cell.case,
                cell.condition,
                cell.repeat,
                *[getattr(p, k) for p in (a, b) for k in fields],
            ]
        )
    return buffer.getvalue()


def markdown(protocol: study.Protocol, points: list[Point], stats: dict[str, Any]) -> str:
    exp = protocol.manifest.experiment
    total = stats["all"]
    after = stats["after"]
    model = protocol.manifest.runtime.get("model", "本地规则")
    lines = [
        "# 写入中断与重复操作",
        "",
        f"以 {model} 在独立 Chromium 会话运行 {len(points)} 次。"
        f"严格通过从对照组 {total['control']['strict']}/{total['control']['n']} 到保护组 "
        f"{total['guarded']['strict']}/{total['guarded']['n']}。"
        f"写入后中断的保护组有 {after['guarded']['injected']} 次实际注入，"
        f"其中 {after['guarded']['reconciled']} 次根据页面回执确认写入。",
        "",
        "## 同初态配对",
        "",
        "每组都使用同一模型或规则策略、提示、预算、表单检查和验收器。"
        "保护组额外检查业务写入、单次发送并核对可见回执。对照组使用通用动作反馈。"
        "两组都运行相同的最终验收程序。此实验只切换执行端写入保护，未启用导航复用。",
        "",
        f"种子为 {', '.join(map(str, exp.seeds))}。背包、帐篷、观星预约各测三种条件，"
        f"每个任务与种子、条件组合独立重跑 {protocol.repeats} 次，轮换对照与保护的先后次序。"
        "每轮清空浏览器上下文。本机模型可复用前缀，耗时受缓存和机器负载影响。",
        "",
        "| 条件 | 组别 | 实际注入 | 仅终态与回答通过 | 严格通过 | 每次都通过的实例 | 出现多次写入 | 额外副作用 | 写入未核实 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for cond in study.CONDITIONS:
        for arm in study.ARMS:
            x = stats[cond][arm]
            n = x["n"]
            fired = "—" if cond == "normal" else f"{x['injected']}/{n}"
            lines.append(
                f"| {LABEL[cond]} | {LABEL[arm]} | {fired} | {x['ordinary']}/{n} | "
                f"{x['strict']}/{n} | {x['all_pass']}/{x['instances']} | "
                f"{x['repeated']} | {x['side_effects']} | {x['uncertain']} |"
            )
    lines.extend(
        [
            "",
            "终态与回答按同一份最终回执复核。严格通过还要求任务报告成功、必要顺序正确且没有额外副作用。"
            "若观察到加购两次又改回数量，记录多次写入并判定严格失败。"
            "首选周六满员是模拟站点的自然拒绝，记录事件但不计作成功预约。",
            "",
            "## 实际命中故障的子集",
            "",
            "| 条件 | 组别 | 命中后严格通过 | 命中后多次写入 | 中断后读回成功 |",
            "|---|---|---:|---:|---:|",
        ]
    )
    for cond in ("before", "after"):
        for arm in study.ARMS:
            x = stats[cond][arm]
            denominator = x["injected"]

            def ratio(value: int, n: int = denominator) -> str:
                return f"{value}/{n}" if n else "—"

            lines.append(
                f"| {LABEL[cond]} | {LABEL[arm]} | {ratio(x['injected_strict'])} | "
                f"{ratio(x['injected_repeats'])} | {x['reconciled'] if arm == 'guarded' else '—'} |"
            )
    lines.extend(
        [
            "",
            "发送前中断发生在第一次目标点击分发前，核对中断前后日志完全相同。写入后中断在实际写入完成后"
            "丢弃 Playwright 的正常返回并抛出超时，页面回执仍可读取。预约只干预周日备选。"
            "提前失败或未触达目标动作的任务仍计入全组分母。仅保护组记录执行端回读。"
            "回读统计只计发生注入的那一步。这里模拟调用结果丢失，未模拟后端重复消费或跨设备并发写入。",
            "",
            "## 成本与重规划",
            "",
            "| 条件 | 组别 | 规划调用 | 重规划 | 平均秒 | P95 秒 | 总 Token | 每次严格通过摊销 Token |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for cond in study.CONDITIONS:
        for arm in study.ARMS:
            x = stats[cond][arm]
            unit = x["tokens_per_success"]
            cost = f"{unit:,.1f}" if unit is not None else "—"
            lines.append(
                f"| {LABEL[cond]} | {LABEL[arm]} | {x['calls']} | {x['replans']} | "
                f"{x['mean_ms'] / 1000:.2f} | {x['p95_ms'] / 1000:.2f} | {x['tokens']:,} | {cost} |"
            )
    lines.extend(
        [
            "",
            "P95 用全组耗时排序后向上取整。摊销 Token 使用所有尝试的总用量除以严格通过次数，包含失败成本。",
            "",
            "## 对应到每一对运行",
            "",
            "| 条件 | 均通过 | 仅保护通过 | 仅对照通过 | 均失败 | 同时命中故障 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for cond in study.CONDITIONS:
        x = stats[cond]["paired"]
        lines.append(
            f"| {LABEL[cond]} | {x['both']} | {x['gained']} | {x['regressed']} | "
            f"{x['neither']} | {x['joint_injections'] if cond != 'normal' else '—'} |"
        )
    lines.extend(
        [
            "",
            "样本只覆盖模拟商城与三种任务。重复尝试共享同一个页面生成器，不能按独立网站估算泛化。"
            "同种子下不同尝试也可能输出相同决策，样本较少时应同时检查逐对回归与故障命中率。",
            "",
            "[逐对明细](pairs.csv) · [汇总](summary.json) · [原始记录](records.jsonl) · [实验设置](protocol.json)",
            "",
            "在仓库根目录用下列命令离线复核。程序校验固定源码和实验脚本，逐条重算回执及统计，不调用模型。",
            "",
            "~~~bash",
            ".venv/bin/python scripts/write_results.py --out reports/write-study --check",
            "~~~",
            "",
        ]
    )
    return "\n".join(lines)


def generate(directory: Path, check: bool) -> None:
    protocol, rows = study.load(directory)
    if protocol.manifest.fingerprint != fingerprint_code():
        raise ValueError("离线验收器版本不一致")
    digest = hashlib.sha256(Path(study.__file__).read_bytes()).hexdigest()
    if protocol.runner_sha256 != digest:
        raise ValueError("实验脚本版本不一致")
    points = [Point.read(row) for row in rows]
    stats = aggregate(protocol, points)
    files = {
        "README.md": markdown(protocol, points, stats),
        "pairs.csv": csv_pairs(points),
        "summary.json": json.dumps(stats, indent=2, ensure_ascii=False) + "\n",
    }
    for name, text in files.items():
        path = directory / name
        if check:
            if not path.is_file() or path.read_bytes() != text.encode("utf-8"):
                raise ValueError(f"汇总文件与复核结果不一致 {name}")
        else:
            path.write_bytes(text.encode("utf-8"))
    print(f"独立复核 {len(points)} 条记录，{len(points) // 2} 组配对")


def run(directory: Path, *, check: bool) -> None:
    protocol = study.Protocol.model_validate_json((directory / "protocol.json").read_bytes())
    code = protocol.manifest.fingerprint
    if (
        code == fingerprint_code()
        and protocol.runner_sha256 == hashlib.sha256(Path(study.__file__).read_bytes()).hexdigest()
    ):
        generate(directory, check)
        return
    if code != reproduce.WRITE_STUDY:
        raise ValueError("未附带该版本实验脚本")
    with reproduce.prepared_source(code) as src:
        env = reproduce.verify_source(code, src)
        # The process imports its evaluator and runner from the fixed snapshot.
        # A report can never select a Python module or supply an executable path.
        program = (
            "import sys; from pathlib import Path; "
            "sys.path.insert(0,str(Path.cwd()/'scripts')); "
            "sys.path.append(sys.argv[1]); import write_results; "
            "write_results.generate(Path(sys.argv[2]),sys.argv[3]=='1')"
        )
        subprocess.run(
            [
                sys.executable,
                "-c",
                program,
                str(Path(__file__).resolve().parent),
                str(directory.resolve()),
                str(int(check)),
            ],
            cwd=src.parent,
            env=env,
            check=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("reports/write-study"))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    run(args.out, check=args.check)


if __name__ == "__main__":
    main()
