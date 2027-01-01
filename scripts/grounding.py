"""Post-hoc analysis of the first swatch activated in a completed lab trial.

No part of this script is imported by the agent or run inside its decision loop.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from reproduce import ROOT, prepared_source, read_report, verify_archived_lab, verify_source

from webpilot.eval.report import Trial
from webpilot.lab.scenarios import SCENARIOS
from webpilot.lab.world import make_world
from webpilot.models import Mode

TARGETS = {"color": "橙色", "blue": "蓝色"}
PRODUCT = "云岫轻量帐篷"


@dataclass(frozen=True)
class Selection:
    trial: Trial
    expected: str
    sequence: tuple[str, ...]

    @property
    def accurate(self) -> bool:
        return bool(self.sequence and self.sequence[0] == self.expected)

    @property
    def recovered(self) -> bool:
        return bool(self.sequence and not self.accurate and self.trial.success)


def measure(trial: Trial, colors: list[str] | None = None) -> Selection:
    if trial.case not in TARGETS or trial.result.goal != SCENARIOS[trial.case].goal:
        raise ValueError("色样任务或实际指令与预设不一致")
    if colors is None:
        colors = make_world(trial.seed).product(PRODUCT).swatches
    chosen = []
    for step in trial.trace:
        if step.title.split(" · ")[0] != PRODUCT or step.outcome != "ok":
            continue
        if step.tool != "click" and not (step.tool == "press" and step.value in {"Space", "Enter"}):
            continue
        # DOM observation gives the button's visible numeral, AX its accessible name.
        pattern = r"(?:色样\s*)?(\d+)" if trial.mode == Mode.DOM else r"色样\s*(\d+)"
        match = re.fullmatch(pattern, step.element)
        if match and 1 <= int(match[1]) <= len(colors):
            chosen.append(colors[int(match[1]) - 1])
    if trial.success and TARGETS[trial.case] not in chosen:
        raise ValueError(f"通过的任务 {trial.key} 中没有找到可确认的正确色样动作")
    return Selection(trial, TARGETS[trial.case], tuple(chosen))


def archived_colors(src: Path, env: dict[str, str], seeds: tuple[int, ...]) -> dict[str, list[str]]:
    """Use the verified version's generator, never the live store for an old trial."""
    lab = src / "webpilot/lab"
    if (lab / "scenarios.py").read_bytes() != (ROOT / "src/webpilot/lab/scenarios.py").read_bytes():
        raise ValueError("当前实验任务与记录不同，不能据此恢复色样顺序")
    # Only the reviewed layouts are known to number buttons in swatch-array order.
    layout = hashlib.sha256((lab / "static/app.js").read_bytes()).hexdigest()
    if layout not in {
        "fd51e7aa4e00bd60b8691881b084560845c9ca7d35a3776355ca026106f393a7",  # basket refresh
        "dc8f227a83b939e9e08b51f9d9618dc50fa61b0b48f63316c18531ba127d764c",  # scoped lookup
    }:
        verify_archived_lab(src)
    command = (
        "import json,sys\n"
        "from webpilot.lab.world import make_world\n"
        "seeds, product = json.load(sys.stdin)\n"
        "print(json.dumps({s: make_world(s).product(product).swatches for s in seeds}))"
    )
    raw = subprocess.check_output(
        [sys.executable, "-c", command],
        cwd=ROOT,
        env=env,
        text=True,
        input=json.dumps([seeds, PRODUCT]),
        timeout=30,
    )
    orders: dict[str, list[str]] = json.loads(raw)
    if set(orders) != set(map(str, seeds)) or any(
        sorted(row) != sorted(("蓝色", "绿色", "紫色", "橙色")) for row in orders.values()
    ):
        raise ValueError("实验版本未提供完整的色样顺序")
    return orders


def analyze(directory: Path) -> str:
    report = read_report(directory)
    plan = report.manifest.experiment
    if plan.suite != "lab" or not set(plan.cases).intersection(TARGETS):
        raise ValueError("仅支持包含 color 或 blue 的商城报告")
    with prepared_source(report.manifest.fingerprint) as src:
        env = verify_source(report.manifest.fingerprint, src)
        colors = archived_colors(src, env, plan.seeds)
    rows = [measure(t, colors[str(t.seed)]) for t in report.trials if t.case in TARGETS]
    lines = [
        "## " + (directory.name if directory.is_dir() else directory.parent.name),
        "",
        "| 模式 | 首次选对 / 全部 | 未记录选择 | 首选错误后通过 | 最终通过 / 全部 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for mode in plan.modes:
        group = [s for s in rows if s.trial.mode == mode]
        n = len(group)
        lines.append(
            f"| {mode} | {sum(s.accurate for s in group)}/{n} | "
            f"{sum(not s.sequence for s in group)} | {sum(s.recovered for s in group)} | "
            f"{sum(s.trial.success for s in group)}/{n} |"
        )
    lines.extend(
        [
            "",
            "| 种子 | 目标 | 模式 | 实际选色顺序 | 首次命中 | 最终通过 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in rows:
        trial = row.trial
        trace = " → ".join(row.sequence) or "未记录"
        lines.append(
            f"| {trial.seed} | {row.expected} | {trial.mode} | {trace} | "
            f"{'是' if row.accurate else '否'} | {'是' if trial.success else '否'} |"
        )
    return "\n".join(lines)


def render(sources: list[Path]) -> str:
    sections = [analyze(source) for source in sources]
    return (
        "# 色样定位与最终成功率\n\n"
        "仅分析商城中指定颜色的两类任务。首次命中以所有目标任务为分母，没有记录到选择的任务也计入。\n"
        "读取完整评测后，按种子恢复色样顺序，将帐篷页执行成功的点击或按键与按钮文字配对。被拦截的动作不计入选色顺序。\n"
        "序号还原只用于事后分析，未传入模型。一次命中也可能是猜中，不能据此推断通用视觉能力。\n\n"
        + "\n\n".join(sections)
        + "\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        print(render(args.reports), end="")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
