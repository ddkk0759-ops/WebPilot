"""Recompute MiniWoB table-to-form scores, paired changes and costs from bench reports."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from webpilot.eval.miniwob import CATALOG_SHA256, REVISION, TABLE_TASKS
from webpilot.eval.report import Experiment, Report, Trial
from webpilot.models import Budget, Mode, Policy, Status

ROOT = Path(__file__).resolve().parents[1] / "reports" / "forms-v7"
Split = Literal["dev", "holdout"]
SEEDS: dict[Split, tuple[int, ...]] = {
    "dev": (42, 101, 202, 303, 404, 505),
    "holdout": (
        601,
        607,
        613,
        617,
        619,
        631,
        641,
        643,
        647,
        653,
        659,
        661,
        673,
        677,
        683,
        691,
        701,
        709,
    ),
}
REVISIONS = {
    "original": "1570cd4ad6f927df8d97117378e3a7b042ea8498eafac821c2fbd509d480325d",
    "labels": "c12d8b90bd1a67de3184fbe860e407dee71ace9fc65e14cee7136c0e69ce8380",
    "paired": "c65c88431eec2483bd456e7ba831f146ea879b0d1f2eec630421148b76e2c72c",
}
RUNTIME = {
    "browsergym": "0.13.3",
    "browsergym_miniwob": "0.13.3",
    "miniwob_sha256": CATALOG_SHA256,
    "model": "qwen3-vl-4b",
    "backend": "local",
    "temperature": "0",
    "response_format": "json_object",
    "model_timeout": "90.0",
    "max_output": "380",
    "context_window": "5120",
}


def experiment(split: Split) -> Experiment:
    return Experiment(
        suite="miniwob",
        cases=TABLE_TASKS,
        seeds=SEEDS[split],
        modes=(Mode.AUTO,),
        policy=Policy.MODEL,
        budget=Budget(steps=6, replans=3),
    )


def won(row: Trial) -> bool:
    return row.result.status == Status.SUCCEEDED


def verify_trial(row: Trial) -> None:
    result = row.result
    metrics = result.metrics
    trace = row.trace
    usage = metrics.usage
    if (
        result.engine != "browsergym"
        or result.status not in (Status.SUCCEEDED, Status.FAILED)
        or not result.goal
        or not 1 <= metrics.steps <= 6
        or len(trace) != metrics.steps
        or [s.index for s in trace] != list(range(1, metrics.steps + 1))
    ):
        raise ValueError(f"运行记录与任务不符 {row.key}")
    if (
        usage.estimated
        or min(usage.input_tokens, usage.output_tokens, usage.calls, usage.images) < 0
        or sum(s.tokens for s in trace) != usage.tokens
        or any(s.tokens <= 0 for s in trace)
        or sum("vision" in s.channels for s in trace) != usage.images
        or metrics.vision_steps != usage.images
        or len(trace) != usage.calls
        or any(s.reused or s.receipt_answer or s.evidence_stop for s in trace)
    ):
        raise ValueError(f"模型用量与逐步记录不符 {row.key}")
    if any(s.outcome in {"reward", "no_reward"} for s in trace[:-1]):
        raise ValueError(f"环境终止后仍有动作 {row.key}")
    check = result.check
    last = trace[-1].outcome if trace else ""
    if check is None:
        if won(row) or not (
            (last == "loop" and result.error_code == "loop")
            or (last == "ok" and metrics.steps == 6 and result.error_code == "step_limit")
        ):
            raise ValueError(f"缺少环境奖励 {row.key}")
        return
    if (
        not check.independent
        or check.passed != won(row)
        or result.error_code != (None if won(row) else "no_reward")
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
    report = Report.model_validate_json((ROOT / f"{version}-{split}.json").read_bytes())
    manifest = report.manifest
    runtime = manifest.runtime
    if (
        manifest.fingerprint != REVISIONS[version]
        or manifest.experiment != experiment(split)
        or any(runtime.get(k) != v for k, v in RUNTIME.items())
        or runtime.get("miniwob") != ("custom" if version == "original" else REVISION)
    ):
        raise ValueError(f"配置与预定方案不符 {version} {split}")
    for trial in report.trials:
        verify_trial(trial)
    return report


def compare(split: Split) -> dict[str, Report]:
    versions = ("original", "labels", "paired") if split == "dev" else ("original", "paired")
    result = {name: read(split, name) for name in versions}
    ids = [t.result.id for report in result.values() for t in report.trials]
    if len(ids) != len(set(ids)):
        raise ValueError("报告重复使用了同一次运行")
    base = result["original"]
    for report in result.values():
        if any(
            report.manifest.runtime.get(k) != v
            for k, v in base.manifest.runtime.items()
            if k != "miniwob"
        ) or any(
            a.key != b.key or a.result.goal != b.result.goal
            for a, b in zip(base.trials, report.trials, strict=True)
        ):
            raise ValueError("环境版本或配对任务的英文目标不同")
    return result


@dataclass(frozen=True, slots=True)
class Score:
    total: int
    passed: int
    direct: int
    calls: int
    images: int
    tokens: int


def score(trials: list[Trial]) -> Score:
    return Score(
        total=len(trials),
        passed=sum(map(won, trials)),
        direct=sum(won(t) and len(t.trace) == (2 if t.case == "read-table" else 3) for t in trials),
        calls=sum(t.result.metrics.usage.calls for t in trials),
        images=sum(t.result.metrics.usage.images for t in trials),
        tokens=sum(t.result.metrics.usage.tokens for t in trials),
    )


def describe(split: Split) -> None:
    reports = compare(split)
    print(split, "通过   最少步通过  调用  图像  Token")
    for name, report in reports.items():
        for task in (*TABLE_TASKS, "all"):
            s = score([t for t in report.trials if task == "all" or t.case == task])
            print(
                f"{name:9} {task:13} {s.passed}/{s.total}  {s.direct:2}  {s.calls:3}  {s.images:3}  {s.tokens:,}"
            )
    pairs = list(zip(reports["original"].trials, reports["paired"].trials, strict=True))
    for state, label in (((False, True), "转为通过"), ((True, False), "从通过退步")):
        changes = [f"{a.case}/{a.seed}" for a, b in pairs if (won(a), won(b)) == state]
        print(label, len(changes), " ".join(changes))
    before, after = (score(reports[key].trials) for key in ("original", "paired"))
    print(f"总 Token 变化 {after.tokens / before.tokens - 1:+.1%}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--dev", action="store_true", help="只检查开发组")
    options = cli.parse_args()
    describe("dev")
    if not options.dev:
        describe("holdout")
