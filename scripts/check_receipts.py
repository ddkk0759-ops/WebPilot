"""Rebuild and audit a paired optional local-answer experiment, without calling a model."""

from __future__ import annotations

import argparse
import csv
import io
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Literal

from reproduce import ROOT, V5_RECEIPT, prepared_source, read_report, verify_source

from webpilot.eval.report import Experiment, Report, Trial
from webpilot.lab.scenarios import SCENARIOS
from webpilot.models import Mode, Policy
from webpilot.web.replay import report_html

SEEDS = (7411, 7481, 7563)
OFF = "receipt-v5-off"
ON = "receipt-v5-on"
PAIR = f"#reports/{ON}/pair/{OFF}.auto/{ON}.auto"
GROUPS = ("仅替换末步", "前序也有变化", "其他")


def operations(trial: Trial) -> tuple[tuple[object, ...], ...]:
    """Match reported page/action/effect fields, not step durations or model wording."""
    return tuple(
        (
            s.title,
            s.tool,
            s.element,
            s.value,
            s.outcome,
            tuple(s.channels),
            s.effect.operation if s.effect else None,
            s.effect.status if s.effect else None,
            s.effect.before if s.effect else None,
            s.effect.after if s.effect else None,
        )
        for s in trial.trace[:-1]
    )


@dataclass(frozen=True)
class Pair:
    base: Trial
    enabled: Trial

    @property
    def group(self) -> Literal["仅替换末步", "前序也有变化", "其他"]:
        if not (self.base.success and self.enabled.success):
            return "其他"
        a, b = self.base.trace[-1], self.enabled.trace[-1]
        if not (
            a.tool == b.tool == "finish" and a.usage and a.usage.calls == 1 and b.receipt_answer
        ):
            return "其他"
        return "仅替换末步" if operations(self.base) == operations(self.enabled) else "前序也有变化"

    @property
    def fragment(self) -> str:
        return f"{PAIR}/{self.base.case}/{self.base.seed}"


def validate_run(trial: Trial) -> None:
    metrics = trial.result.metrics
    check = trial.result.check
    audit = check.assessment if check else None
    if (
        not trial.trace
        or not audit
        or metrics.usage.estimated
        or any(not s.usage or s.usage.estimated for s in trial.trace)
        or any(s.reused or s.evidence_stop for s in trial.trace)
        or len(trial.trace) != metrics.steps
    ):
        raise ValueError(f"缺少可计量的完整实验记录 {trial.key}")
    for field in ("calls", "images", "input_tokens", "output_tokens"):
        if sum(getattr(s.usage, field) for s in trial.trace) != getattr(metrics.usage, field):
            raise ValueError(f"逐步模型用量不符 {trial.key}")
    for s in trial.trace:
        if not s.usage or s.usage.calls != int(not s.receipt_answer):
            raise ValueError(f"步骤来源与调用次数不符 {trial.key}")
    if trial.success:
        end = trial.trace[-1]
        if (
            end.tool != "finish"
            or end.outcome != "verified"
            or end.value != trial.result.answer
            or audit.repeated
            or audit.violations
            or not all((audit.state, audit.answer, audit.order, audit.effects))
            or audit.commits
            != sum(bool(s.effect and s.effect.status == "confirmed") for s in trial.trace)
        ):
            raise ValueError(f"独立核验、提交与回答不一致 {trial.key}")


def match(base: Report, enabled: Report) -> list[Pair]:
    seen: set[str] = set()
    for report, flag in ((base, False), (enabled, True)):
        m = report.manifest
        expected = Experiment(
            policy=Policy.MODEL,
            suite="lab",
            seeds=SEEDS,
            modes=(Mode.AUTO,),
            finish_from_receipt=flag,
        )
        if (
            m.experiment != expected
            or m.fingerprint != V5_RECEIPT
            or m.runtime != base.manifest.runtime
            or m.runtime.get("backend") != "local"
            or m.runtime.get("model") != "qwen3-vl-4b"
            or m.runtime.get("temperature") != "0"
            or m.runtime.get("response_format") != "json_object"
            or m.runtime.get("context_window") != "5120"
            or [t.key for t in report.trials] != expected.grid()
        ):
            raise ValueError("对照实验版本、任务、种子、模型或预算不一致")
        for t in report.trials:
            if t.result.id in seen or t.result.goal != SCENARIOS[t.case].goal:
                raise ValueError(f"重复使用运行记录或目标不一致 {t.key}")
            seen.add(t.result.id)
            t.verify_receipt_usage(expected)
            validate_run(t)
    lookup = {t.key: t for t in enabled.trials}
    return [Pair(t, lookup[t.key]) for t in base.trials]


def table(pairs: list[Pair]) -> bytes:
    data = io.StringIO(newline="")
    rows = csv.writer(data)
    names = (
        "passed",
        "steps",
        "calls",
        "input",
        "output",
        "images",
        "tokens",
        "elapsed_ms",
        "commits",
        "receipt_answers",
    )
    rows.writerow(
        [
            "case",
            "seed",
            "change",
            *[f"{p}_{k}" for p in ("off", "on") for k in names],
            "delta_calls",
            "delta_tokens",
            "delta_ms",
        ]
    )
    for pair in pairs:
        cells: list[str | int | None] = []
        for t in (pair.base, pair.enabled):
            m, u = t.result.metrics, t.result.metrics.usage
            audit = t.result.check.assessment if t.result.check else None
            cells.extend(
                [
                    int(t.success),
                    m.steps,
                    u.calls,
                    u.input_tokens,
                    u.output_tokens,
                    u.images,
                    u.tokens,
                    m.elapsed_ms,
                    audit.commits if audit else None,
                    m.receipt_answers,
                ]
            )
        a, b = pair.base.result.metrics, pair.enabled.result.metrics
        rows.writerow(
            [
                pair.base.case,
                pair.base.seed,
                pair.group,
                *cells,
                b.usage.calls - a.usage.calls,
                b.usage.tokens - a.usage.tokens,
                b.elapsed_ms - a.elapsed_ms,
            ]
        )
    return data.getvalue().encode("utf-8-sig")


def summary(trials: list[Trial]) -> dict[str, int]:
    usage = [t.result.metrics.usage for t in trials]
    audits = [t.result.check.assessment for t in trials if t.result.check]
    return {
        "独立核验通过": sum(t.success for t in trials),
        "模型调用次数": sum(u.calls for u in usage),
        "输入 Token": sum(u.input_tokens for u in usage),
        "输出 Token": sum(u.output_tokens for u in usage),
        "总 Token": sum(u.tokens for u in usage),
        "模型收到的图片": sum(u.images for u in usage),
        "浏览器动作": sum(t.result.metrics.actions for t in trials),
        "业务写入": sum((a.commits or 0) for a in audits if a),
        "重复提交": sum(a.repeated for a in audits if a),
        "本机整理答案": sum(t.result.metrics.receipt_answers for t in trials),
        "总耗时（毫秒）": sum(t.result.metrics.elapsed_ms for t in trials),
    }


def render(pairs: list[Pair]) -> str:
    left = summary([p.base for p in pairs])
    right = summary([p.enabled for p in pairs])
    changes = [
        p.enabled.result.metrics.usage.tokens - p.base.result.metrics.usage.tokens for p in pairs
    ]
    lower = sum(delta < 0 for delta in changes)
    higher = sum(delta > 0 for delta in changes)
    both = sum(p.base.success and p.enabled.success for p in pairs)
    worse = sum(p.base.success and not p.enabled.success for p in pairs)
    better = sum(p.enabled.success and not p.base.success for p in pairs)
    lines = [
        "# 有了回执，还要再问一次模型吗？",
        "",
        f"[打开逐项对照](../receipts.html{PAIR})　·　[下载配对明细](receipts.csv)　·　"
        "[关闭时的原始记录](../../reports/receipt-v5-off/)　·　[开启时的原始记录](../../reports/receipt-v5-on/)",
        "",
        f"这次用同一个本机模型跑了 {len(pairs)} 对模拟商城任务。"
        f"开启后，程序直接从回执整理了 {right['本机整理答案']} 次答案。两组共同通过 {both} 对，"
        f"新通过 {better} 对，新失败 {worse} 对。",
        "",
        "## 全部任务的开销",
        "",
        "| 指标 | 关闭 | 开启 | 开启减关闭 | 相对变化 |",
        "|---|---:|---:|---:|---:|",
    ]
    for key, x in left.items():
        y = right[key]
        relative = f"{(y - x) / x:+.1%}" if x and x != y else ("0%" if x else "—")
        lines.append(f"| {key} | {x:,} | {y:,} | {y - x:+,} | {relative} |")
    lines += [
        "",
        f"逐对看，总 Token 下降 {lower} 对、不变 {changes.count(0)} 对、增加 {higher} 对。"
        f"每对用量变化的中位数为 {median(changes):+,.1f} Token。"
        "用量来自服务端逐次计数。两轮先关后开，缓存、冷启动和本机负载都会影响耗时，不能据此承诺提速幅度。",
        "",
        "## 哪些差异来自最后一步？",
        "",
        "| 分组 | 任务对 | 调用变化 | Token 变化 |",
        "|---|---:|---:|---:|",
    ]
    for group in GROUPS:
        subset = [p for p in pairs if p.group == group]
        a, b = summary([p.base for p in subset]), summary([p.enabled for p in subset])
        lines.append(
            f"| {group} | {len(subset)} | {b['模型调用次数'] - a['模型调用次数']:+} | "
            f"{b['总 Token'] - a['总 Token']:+,} |"
        )
    lines += [
        "",
        "前两组要求双方都通过，关闭时最后一步调用一次模型，开启时最后一步为本机整理。"
        "对比此前的页面标题、动作、控件名、输入、感知通道和操作结果。"
        "仅替换末步指这些字段一致，模型的措辞和内部状态仍可能不同。其他组保留跨页比较、未触发和未共同通过的任务。",
        "",
        "| 任务与种子 | 通过（关 / 开） | 分组 | 调用（关 / 开） | Token（关 / 开） |",
        "|---|---|---|---:|---:|",
    ]
    for p in pairs:
        a_trial, b_trial = p.base, p.enabled
        u, v = a_trial.result.metrics.usage, b_trial.result.metrics.usage
        label = f"{SCENARIOS[a_trial.case].title} · {a_trial.seed}"
        lines.append(
            f"| [{label}](../receipts.html{p.fragment}) | "
            f"{'是' if a_trial.success else '否'} / {'是' if b_trial.success else '否'} | "
            f"{p.group} | {u.calls} / {v.calls} | {u.tokens:,} / {v.tokens:,} |"
        )
    lines += [
        "",
        "## 方法与边界",
        "",
        "两组共用 Qwen3-VL-4B、本机 Chromium、自动感知、16 步、180 秒、4 次重规划。"
        "三个种子为 7411、7481、7563，各覆盖 8 个既有任务，包括一组带欢迎弹窗的页面。"
        "模型温度为 0，输入窗口为 5120。只切换 `--finish-from-receipt`，不启用只读导航复用或提前停止。",
        "",
        "订单、预约、购物袋和用券必须有紧邻的可核对操作。重读页面前后保持一致，"
        "页面文字与无障碍树都能核对，才会用本机程序整理答案。"
        "独立核验仍会读取实际页面和操作记录。比较两件商品重量需要跨页记忆，保留模型作答。"
        "测试的是模型与程序协作后的效果。商品、场景和网站均为模拟数据，不能推断真实商城成功率或商业费用。",
        "",
        "在项目根目录运行 `.venv/bin/python scripts/check_receipts.py` 可离线重算，"
        "或使用 `scripts/reproduce.py reports/receipt-v5-on --out 新目录` 重新调用已配置的模型。",
        "",
        f"两组的执行代码指纹均为 `{V5_RECEIPT}`。",
    ]
    return "\n".join(lines) + "\n"


def build(directory: Path) -> dict[str, bytes]:
    with prepared_source(V5_RECEIPT) as source:
        verify_source(V5_RECEIPT, source)
    data: dict[str, Report] = {}
    for name in (ON, OFF):
        root = directory / name
        data[name] = read_report(root)
        if (root / "README.md").read_text(encoding="utf-8") != data[name].markdown():
            raise ValueError(f"实验汇总与记录不一致 {name}")
    pairs = match(data[OFF], data[ON])
    return {
        "receipts.html": report_html(data),
        "comparisons/receipts.md": render(pairs).encode(),
        "comparisons/receipts.csv": table(pairs),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="重新生成这两份报告的配对页面与表格")
    args = parser.parse_args()
    outputs = build(ROOT / "reports")
    for key, content in outputs.items():
        path = ROOT / "docs" / key
        if args.write:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        elif path.read_bytes() != content:
            raise ValueError(f"配对结果与原始报告不一致 {key}")
    print("已核对 2 份报告、24 个任务对和逐步用量")


if __name__ == "__main__":
    main()
