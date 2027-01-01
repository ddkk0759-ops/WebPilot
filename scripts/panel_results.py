"""Validate the frozen panel trials and summarize all paid decisions, including failures."""

from __future__ import annotations

import argparse
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from webpilot.eval.miniwob import PANEL_TASKS, PANELS_SHA256, REVISION
from webpilot.eval.report import Experiment, Report, TraceEntry, Trial
from webpilot.models import Budget, Mode, Policy, Status, Usage

ROOT = Path(__file__).resolve().parents[1] / "reports" / "panels-v11"
Split = Literal["dev", "holdout"]
SEEDS: dict[Split, tuple[int, ...]] = {
    "dev": (42, 73, 101, 217, 314, 619),
    "holdout": (7123, 7127, 7129, 7151, 7159, 7177, 7187, 7193, 7207, 7211, 7213, 7219),
}
REVISIONS = {
    "original": "56ecd16f312b20f876a99beea384d8f341036675da4b459f12670b1d55e83864",
    "state": "58568ca94707d685a784f9f6b8d09f3652b2ab39712556def98f68c1586dbccd",
    "guided": "deea92ed4ad3629b32429cd3e13af70c23c4b4673c001044383d89778525b81f",
}
RUNTIME = {
    "miniwob": REVISION,
    "miniwob_sha256": PANELS_SHA256,
    "browsergym": "0.13.3",
    "browsergym_miniwob": "0.13.3",
    "model": "qwen3-vl-4b",
    "backend": "local",
    "temperature": "0",
    "response_format": "json_object",
    "context_window": "5120",
    "max_output": "380",
    "model_timeout": "90.0",
}


def experiment(split: Split) -> Experiment:
    return Experiment(
        suite="miniwob",
        cases=PANEL_TASKS[:2] if split == "dev" else PANEL_TASKS[2:],
        seeds=SEEDS[split],
        modes=(Mode.AUTO,),
        policy=Policy.MODEL,
        budget=Budget(steps=8, seconds=180, tokens=80000, replans=4),
    )


def won(row: Trial) -> bool:
    return row.result.status == Status.SUCCEEDED


def verify_trial(row: Trial, *, local: bool = False) -> None:
    run, steps = row.result, row.trace
    metrics = run.metrics
    usage = metrics.usage
    if (
        run.engine != "browsergym"
        or run.status not in {Status.SUCCEEDED, Status.FAILED}
        or not run.goal
        or not 1 <= len(steps) == metrics.steps <= 8
        or [s.index for s in steps] != list(range(1, metrics.steps + 1))
        or any(s.outcome in {"reward", "no_reward"} for s in steps[:-1])
    ):
        raise ValueError(f"运行记录与任务不符 {row.key}")
    if local:
        if usage != Usage() or any(
            s.tokens or s.reused or s.receipt_answer or s.evidence_stop for s in steps
        ):
            raise ValueError(f"本地规则记录中出现模型用量或复用 {row.key}")
    elif (
        usage.estimated
        or usage.calls != len(steps)
        or min(usage.input_tokens, usage.output_tokens) <= 0
        or sum(s.tokens for s in steps) != usage.tokens
        or any(s.tokens <= 0 or s.reused or s.receipt_answer or s.evidence_stop for s in steps)
        or any(s.channels not in (["dom", "ax"], ["dom", "ax", "vision"]) for s in steps)
        or sum("vision" in s.channels for s in steps) != usage.images
        or usage.images != metrics.vision_steps
    ):
        raise ValueError(f"模型用量与逐步记录不符 {row.key}")
    last = steps[-1].outcome
    check = run.check
    if check is None:
        if won(row) or not (
            (
                last in {"loop", "gym_action", "invalid_decision", "stopped"}
                and run.error_code == last
            )
            or (
                run.error_code == "step_limit"
                and len(steps) == 8
                and last not in {"reward", "no_reward"}
            )
        ):
            raise ValueError(f"缺少环境奖励或终止原因 {row.key}")
        return
    if (
        not check.independent
        or check.passed != won(row)
        or run.error_code != (None if won(row) else "no_reward")
        or last != ("reward" if won(row) else "no_reward")
        or check.evidence
        != [
            f"browsergym/miniwob.{row.case}",
            f"seed={row.seed}",
            "reward=1" if won(row) else "reward=0",
        ]
    ):
        raise ValueError(f"环境任务、种子与奖励不一致 {row.key}")


def read(split: Split, version: str) -> Report:
    # Report also checks the entire ordered grid and recomputes summaries.
    report = Report.model_validate_json((ROOT / f"{version}-{split}.json").read_bytes())
    meta = report.manifest
    if (
        meta.experiment != experiment(split)
        or meta.fingerprint != REVISIONS[version]
        or any(meta.runtime.get(k) != v for k, v in RUNTIME.items())
    ):
        raise ValueError(f"运行配置与预定方案不同 {version} {split}")
    for trial in report.trials:
        verify_trial(trial)
    return report


def compare(split: Split) -> dict[str, Report]:
    versions = ("original", "state", "guided") if split == "dev" else ("original", "guided")
    reports = {v: read(split, v) for v in versions}
    original = reports["original"]
    ids = [t.result.id for report in reports.values() for t in report.trials]
    if len(set(ids)) != len(ids):
        raise ValueError("报告重复使用了同一次运行")
    for report in reports.values():
        if report.manifest.runtime != original.manifest.runtime or any(
            a.key != b.key or a.result.goal != b.result.goal
            for a, b in zip(original.trials, report.trials, strict=True)
        ):
            raise ValueError("环境版本或配对任务的指令不同")
    return reports


def rules(split: Split, reports: dict[str, Report]) -> Report:
    """Supplementary deterministic check, excluded from both model comparisons."""
    report = Report.model_validate_json((ROOT / f"rules-{split}.json").read_bytes())
    model = reports["guided"]
    policy = experiment(split).model_copy(update={"policy": Policy.LOCAL})
    runtime = {
        k: v
        for k, v in model.manifest.runtime.items()
        if k
        not in {
            "model",
            "backend",
            "temperature",
            "response_format",
            "context_window",
            "max_output",
            "model_timeout",
            "input_price",
            "output_price",
        }
    }
    if (
        report.manifest.experiment != policy
        or report.manifest.fingerprint != model.manifest.fingerprint
        or report.manifest.runtime != runtime
    ):
        raise ValueError("本地规则环境或配置不同")
    ids = {r.result.id for group in reports.values() for r in group.trials}
    for row, reference in zip(report.trials, model.trials, strict=True):
        verify_trial(row, local=True)
        if (
            row.result.id in ids
            or row.result.goal != reference.result.goal
            or row.key != reference.key
        ):
            raise ValueError("本地规则记录重复或指令不一致")
        ids.add(row.result.id)
    return report


def sent_click(step: TraceEntry) -> bool:
    return step.tool == "click" and step.outcome in {"ok", "reward", "no_reward"}


def heading_clicks(row: Trial) -> list[str]:
    # These expressions are for analyzing recorded labels only. The planner
    # never receives a task identifier and needs no title numbering scheme.
    pattern = (
        r"[1-8]"
        if row.case.endswith("-hard")
        else r"Tab #[1-8]"
        if row.case.startswith("click-tab")
        else r"Section #[1-8]"
    )
    return [
        step.element
        for step in row.trace
        if sent_click(step) and re.fullmatch(pattern, step.element)
    ]


@dataclass(frozen=True, slots=True)
class Score:
    total: int
    passed: int
    calls: int
    images: int
    tokens: int
    clicks: int
    repeats: int
    loops: int


def score(trials: Iterable[Trial]) -> Score:
    rows = list(trials)
    headings = [heading_clicks(row) for row in rows]
    return Score(
        total=len(rows),
        passed=sum(map(won, rows)),
        calls=sum(t.result.metrics.usage.calls for t in rows),
        images=sum(t.result.metrics.usage.images for t in rows),
        tokens=sum(t.result.metrics.usage.tokens for t in rows),
        clicks=sum(sent_click(s) for t in rows for s in t.trace),
        repeats=sum(len(names) - len(set(names)) for names in headings),
        loops=sum(s.outcome == "loop" for t in rows for s in t.trace),
    )


def describe(split: Split) -> None:
    reports = compare(split)
    print(split, "正奖励 / 运行数，调用，图像，Token，记录为已执行的点击，重复标题点击，循环拦截")
    base = reports["original"].trials
    for name, report in reports.items():
        for task in (*experiment(split).cases, "全部"):
            x = score(r for r in report.trials if task == "全部" or r.case == task)
            print(
                name,
                task,
                f"{x.passed}/{x.total}",
                x.calls,
                x.images,
                x.tokens,
                x.clicks,
                x.repeats,
                x.loops,
            )
        if name != "original":
            changed = [(a, b) for a, b in zip(base, report.trials, strict=True) if won(a) != won(b)]
            for passed in (True, False):
                diff = [f"{b.case}/{b.seed}" for _, b in changed if won(b) == passed]
                print("改善" if passed else "退步", len(diff), *diff)
    local = rules(split, reports)
    print("单独复查本地规则表现，未并入模型结果")
    same = sum(
        won(a)
        and won(b)
        and [(s.tool, s.element) for s in a.trace] == [(s.tool, s.element) for s in b.trace]
        for a, b in zip(local.trials, reports["guided"].trials, strict=True)
    )
    print("与进度提示版都成功，且工具与控件名称序列一致", same)
    for task in (*experiment(split).cases, "全部"):
        rows = [r for r in local.trials if task == "全部" or task == r.case]
        print(task, f"{sum(map(won, rows))}/{len(rows)}", sum(len(r.trace) for r in rows), "步")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--dev", action="store_true", help="只检查开发组")
    args = cli.parse_args()
    describe("dev")
    if not args.dev:
        describe("holdout")
