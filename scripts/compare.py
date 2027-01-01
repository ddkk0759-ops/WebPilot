"""Paired report comparison with no additional model calls."""

from __future__ import annotations

import argparse
import csv
import io
import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean, median

from webpilot.eval.report import Report, Summary, Trial
from webpilot.models import Mode

Key = tuple[int, str]


@dataclass(frozen=True)
class Group:
    name: str
    report: Report
    summary: Summary
    rows: dict[Key, Trial]

    @classmethod
    def read(cls, directory: Path, mode: Mode) -> Group:
        source = directory / "report.json" if directory.is_dir() else directory
        report = Report.model_validate_json(source.read_bytes())
        summary = next((s for s in report.summaries if s.mode == mode), None)
        if not summary:
            raise ValueError(f"{source} 中找不到 {mode} 模式")
        rows = {(t.seed, t.case): t for t in report.trials if t.mode == mode}
        return cls(f"{source.parent.name} / {mode}", report, summary, rows)

    def cost(self, rates: tuple[float, float] | None) -> float | None:
        if rates:
            return (
                self.summary.input_tokens * rates[0] + self.summary.output_tokens * rates[1]
            ) / 1e6
        return self.summary.total_cost_usd


def difference(base: float, candidate: float) -> str:
    return f"{candidate / base - 1:+.1%}" if base else "—"


def money(cost: float | None) -> str:
    return "未计价" if cost is None else f"${cost:.6f}"


def validate_pair(first: Group, second: Group) -> None:
    exp = first.report.manifest.experiment
    other = second.report.manifest.experiment
    if exp.suite != other.suite or first.rows.keys() != second.rows.keys():
        raise ValueError("只比较同一套件、相同任务和种子集合的完整结果")
    if exp.budget != other.budget:
        raise ValueError("执行预算不同，无法作同预算对照")
    if any(first.rows[key].result.goal != second.rows[key].result.goal for key in first.rows):
        raise ValueError("存在相同任务名与种子但实际目标不同的记录")


def pairs_csv(groups: Iterable[tuple[Group, Group]]) -> str:
    """Emit one row per matched case/seed, without free-form prompts or model outputs."""

    def safe(value: str) -> str:
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value

    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    metrics = ("steps", "actions", "elapsed_ms", "replans", "calls", "images", "tokens")
    writer.writerow(
        [
            "baseline",
            "candidate",
            "case",
            "seed",
            "transition",
            "before_success",
            "after_success",
            "before_status",
            "after_status",
            "before_estimated",
            "after_estimated",
            *(f"{key}_{name}" for name in metrics for key in ("before", "after", "delta")),
        ]
    )
    for first, second in groups:
        validate_pair(first, second)
        for key, before in first.rows.items():
            after = second.rows[key]
            result = {
                (True, True): "both",
                (False, True): "gain",
                (True, False): "loss",
                (False, False): "neither",
            }[before.success, after.success]
            a, b = before.result, after.result
            values: list[int] = []
            for name in metrics:
                pair = [
                    getattr(m.usage if name in {"calls", "images", "tokens"} else m, name)
                    for m in (a.metrics, b.metrics)
                ]
                values.extend([*pair, pair[1] - pair[0]])
            writer.writerow(
                [
                    safe(first.name),
                    safe(second.name),
                    safe(before.case),
                    before.seed,
                    result,
                    int(before.success),
                    int(after.success),
                    a.status.value,
                    b.status.value,
                    int(a.metrics.usage.estimated),
                    int(b.metrics.usage.estimated),
                    *values,
                ]
            )
    return output.getvalue()


def render(first: Group, second: Group, rates: tuple[float, float] | None = None) -> str:
    validate_pair(first, second)
    exp = first.report.manifest.experiment
    other = second.report.manifest.experiment
    if rates and not all(math.isfinite(value) and value >= 0 for value in rates):
        raise ValueError("单价必须是非负有限数")
    a, b = first.summary, second.summary
    wins, losses = [], []
    both = 0
    for key, before in first.rows.items():
        after = second.rows[key]
        if before.success and after.success:
            both += 1
        elif after.success:
            wins.append(key)
        elif before.success:
            losses.append(key)
    neither = len(first.rows) - both - len(wins) - len(losses)
    lines = [
        "# 配对结果",
        "",
        f"按任务和随机种子配对，共 {a.total} 对。变化以第一列实验为参照。",
        "",
        f"| 指标 | {first.name} | {second.name} | 变化 |",
        "|---|---:|---:|---:|",
        f"| 成功数 | {a.passed}/{a.total} | {b.passed}/{b.total} | {b.passed - a.passed:+d} |",
        f"| 成功率 | {a.passed / a.total:.1%} | {b.passed / b.total:.1%} | "
        f"{100 * (b.passed - a.passed) / a.total:+.1f} 个百分点 |",
    ]

    def compare(label: str, left: float, right: float, digits: int = 0) -> None:
        lines.append(
            f"| {label} | {left:,.{digits}f} | {right:,.{digits}f} | {difference(left, right)} |"
        )

    # Use raw paired metrics for ratios, never the rounded display summaries.
    base = [t.result.metrics for t in first.rows.values()]
    candidate = [second.rows[key].result.metrics for key in first.rows]
    compare("平均步数", fmean(m.steps for m in base), fmean(m.steps for m in candidate), 2)
    compare(
        "平均浏览器操作数", fmean(m.actions for m in base), fmean(m.actions for m in candidate), 2
    )
    compare(
        "平均耗时（秒）",
        fmean(m.elapsed_ms for m in base) / 1000,
        fmean(m.elapsed_ms for m in candidate) / 1000,
        2,
    )
    compare("P95 耗时（秒）", a.p95_ms / 1000, b.p95_ms / 1000, 2)
    compare(
        "平均 Token",
        fmean(m.usage.tokens for m in base),
        fmean(m.usage.tokens for m in candidate),
        1,
    )
    if a.passed and b.passed:
        compare(
            "每个成功任务分摊的 Token（含失败开销）",
            (a.input_tokens + a.output_tokens) / a.passed,
            (b.input_tokens + b.output_tokens) / b.passed,
            1,
        )
    for label, field in [
        ("模型调用数", "model_calls"),
        ("模型图片数", "images"),
        ("重规划次数", "replans"),
        ("拦截循环次数", "loops"),
        ("重定位次数", "relocations"),
        ("历史压缩次数", "compressions"),
    ]:
        compare(label, getattr(a, field), getattr(b, field))
    first_cost, second_cost = first.cost(rates), second.cost(rates)
    change = difference(first_cost, second_cost) if first_cost and second_cost is not None else "—"
    name = "假设单价下的总费用" if rates else "记录的 API 总费用"
    lines.append(f"| {name} | {money(first_cost)} | {money(second_cost)} | {change} |")
    lines.extend(
        [
            "",
            "## 时间花在哪里",
            "",
            "每个任务先累加各步耗时，再对所有任务求平均，单位为秒。其他耗时含初始化、等待和中断前未写入轨迹的时间。分项有取整误差。",
            "",
            f"| 阶段 | {first.name} | {second.name} | 变化 |",
            "|---|---:|---:|---:|",
        ]
    )

    def times(group: Group) -> dict[str, float]:
        result = {
            label: sum(getattr(step, attr) for t in group.rows.values() for step in t.trace)
            / len(group.rows)
            / 1000
            for label, attr in [
                ("感知页面", "observe_ms"),
                ("决策与模型请求", "plan_ms"),
                ("执行动作及核验", "execute_ms"),
            ]
        }
        result["其他耗时"] = max(0.0, group.summary.mean_ms / 1000 - sum(result.values()))
        return result

    before_times, after_times = times(first), times(second)
    for label, value in before_times.items():
        compare(label, value, after_times[label], 3)
    lines.extend(
        [
            "",
            "## 同一任务和种子上的变化",
            "",
            f"- 两组都通过 {both} 对，两组都未通过 {neither} 对。",
            f"- 第二组新增通过 {len(wins)} 对，新增失败 {len(losses)} 对。",
            "",
            "| 随机种子 | 第一组通过 | 第二组通过 | 新增通过的任务 | 新增失败的任务 |",
            "|---|---:|---:|---|---|",
        ]
    )
    for seed in exp.seeds:
        keys = [key for key in first.rows if key[0] == seed]
        left_count = sum(first.rows[k].success for k in keys)
        right_count = sum(second.rows[k].success for k in keys)
        gained = "、".join(name for key, name in wins if key == seed) or "—"
        lost = "、".join(name for key, name in losses if key == seed) or "—"
        lines.append(
            f"| {seed} | {left_count}/{len(keys)} | {right_count}/{len(keys)} | {gained} | {lost} |"
        )
    lines.extend(
        [
            "",
            "## 逐对资源变化",
            "",
            "先用比较组减去基准组，再统计差值的方向和中位数。计入全部配对，提前失败也可能减少用量。",
            "",
            "| 指标 | 减少 | 持平 | 增加 | 差值中位数 |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for label, deltas in [
        ("步数", [b.steps - a.steps for a, b in zip(base, candidate, strict=True)]),
        (
            "耗时（毫秒）",
            [b.elapsed_ms - a.elapsed_ms for a, b in zip(base, candidate, strict=True)],
        ),
        ("Token", [b.usage.tokens - a.usage.tokens for a, b in zip(base, candidate, strict=True)]),
        ("图片数", [b.usage.images - a.usage.images for a, b in zip(base, candidate, strict=True)]),
    ]:
        middle = median(deltas)
        typical = f"{middle:+,.1f}".removesuffix(".0") if middle else "0"
        lines.append(
            f"| {label} | {sum(x < 0 for x in deltas)} | {deltas.count(0)} | "
            f"{sum(x > 0 for x in deltas)} | {typical} |"
        )
    matched = [key for key, row in first.rows.items() if row.success and second.rows[key].success]
    if matched:
        lines.extend(
            [
                "",
                "## 两组均通过的子集",
                "",
                f"仅对 {len(matched)} 对均通过的样本比较资源用量，以便检查提前失败对总体均值的影响。"
                + (
                    "所有配对均通过，结果与全量比较相同。"
                    if len(matched) == len(base)
                    else "该子集排除了至少一组失败的样本。"
                ),
                "",
                f"| 指标 | {first.name} | {second.name} | 变化 |",
                "|---|---:|---:|---:|",
            ]
        )
        left = [first.rows[k].result.metrics for k in matched]
        right = [second.rows[k].result.metrics for k in matched]
        compare("平均步数", fmean(s.steps for s in left), fmean(s.steps for s in right), 2)
        compare(
            "平均耗时（秒）",
            fmean(s.elapsed_ms for s in left) / 1000,
            fmean(s.elapsed_ms for s in right) / 1000,
            2,
        )
        compare(
            "平均 Token",
            fmean(s.usage.tokens for s in left),
            fmean(s.usage.tokens for s in right),
            1,
        )
        compare("图片总数", sum(s.usage.images for s in left), sum(s.usage.images for s in right))
    lines.extend(
        [
            "",
            "## 解释边界",
            "",
            "- 首表均值覆盖所有运行，包括失败与提前停止。失败得快也可能降低均值。",
            "- 这里只报告样本内差异。重复的任务与种子并非独立用户样本，不能据此推断开放互联网成功率。",
            "- API 费用不计本机硬件及电力成本。图片数是传给模型的截图张数。",
        ]
    )
    if rates:
        lines.append(
            f"- 重计价按每百万输入 Token ${rates[0]:g}、输出 Token ${rates[1]:g}。这是情景估算，不代表实际账单。"
        )
    if a.estimated or b.estimated:
        lines.append("- 至少一组 Token 数据含估计值。")
    if first.report.manifest.fingerprint != second.report.manifest.fingerprint:
        lines.append("- 两组使用不同版本的执行代码，差异可能来自多项改动。")
    left_env = first.report.manifest.runtime
    right_env = second.report.manifest.runtime
    changed = sorted(
        k for k in left_env.keys() | right_env.keys() if left_env.get(k) != right_env.get(k)
    )
    if changed:
        lines.append("- 两组记录的运行参数存在差异或缺项，涉及 " + "、".join(changed) + "。")
    if exp.policy != other.policy:
        lines.append("- 两组使用不同决策策略。规则只适用于已支持的模板。")
    if exp.reuse_navigation != other.reuse_navigation:
        lines.append("- 两组只读导航设置不同。复用已确认的回执时，打开购物袋这一步无需调用模型。")
    if getattr(exp, "finish_from_receipt", False) != getattr(other, "finish_from_receipt", False):
        lines.append("- 两组回执整理设置不同。本机直接整理的步骤不调用模型，仍需独立核验。")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path, help="参照组报告目录或 report.json")
    parser.add_argument("second", type=Path, nargs="?", help="比较组，省略则使用同一报告")
    parser.add_argument("--from-mode", type=Mode, choices=list(Mode), default=Mode.FUSION)
    parser.add_argument("--to-mode", type=Mode, choices=list(Mode), default=Mode.AUTO)
    parser.add_argument("--pairs-csv", type=Path, help="另存逐对指标，变化列为比较组减基准组")
    parser.add_argument(
        "--rates",
        nargs=2,
        type=float,
        metavar=("INPUT", "OUTPUT"),
        help="假设每百万 Token 美元价格",
    )
    args = parser.parse_args()
    try:
        first = Group.read(args.first, args.from_mode)
        second = Group.read(args.second or args.first, args.to_mode)
        rates = (args.rates[0], args.rates[1]) if args.rates else None
        text = render(first, second, rates)
        if args.pairs_csv:
            data = pairs_csv([(first, second)])
            with args.pairs_csv.open("x", encoding="utf-8-sig", newline="") as stream:
                stream.write(data)
        print(text, end="")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
