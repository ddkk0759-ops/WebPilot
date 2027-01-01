"""Recompute local form changes from independent page events and per-step records."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import form_followup as follow
from form_changes import GOALS, PROPOSALS, TABLE, Example, examples, sources

from webpilot.config import ModelConfig
from webpilot.eval.report import TraceEntry
from webpilot.models import RunResult, Status, Usage

ROOT = Path(__file__).resolve().parents[1] / "reports" / "changes-v8"
VERSIONS = {
    "original": "82f81a73d28d536990c5b61648e52b3db7ec1ebc0ace2e08158472483c2c7e61",
    "refresh": "26d66ee215a57daa9e96e7f870c828ecd6fb9eef307ba62e733eedfbf847e070",
    "bounded": "aa7ad1281af52ae3cfaaea96e69d917b109142e20063d5a4ae415bc0accd9133",
}
RUNTIME = {"engine": "0.13.3", "playwright": "1.66.1"}
Data = dict[str, Any]


def snapshot(route: str, change: str = "stable") -> Data:
    """What the fixture should show. This never reads the page's JS implementation."""
    rows = [["Seat", "P8"], ["Route", "R5"], ["Gate", "E3"]]
    labels = ["Route:", "Seat:"]
    values = ["R5", "" if route == "fill" else "P8"]
    if route == "check":
        rows, labels, values = [], ["Express"], ["false"]
    if route == "select":
        rows, labels, values = [], ["Route"], ["Local"]
    if change == "order":
        rows.append(rows.pop(0))
    if change == "unrelated":
        rows[-1][1] = "E5"
    if change == "autofill":
        values[-1] = {"check": "true", "select": "Scenic"}.get(route, "P2")
    if change == "label":
        labels[-1] = "Class"
    if change == "extra":
        labels.append("Gate:")
        values.append("")
    if change == "source":
        rows[0][1] = "P9"
    if change == "clear":
        values[0] = ""
    if change == "space":
        values[0] += " "
    if change == "duplicate":
        rows.append(["Seat", "P3"])
    if change == "hidden":
        rows.pop(0)
    return dict(
        rows=rows,
        labels=labels,
        values=values,
        busy=change == "loading",
        left=24 if change == "position" else 12,
        clock="09:21" if change == "clock" else "09:20",
        button="Save for later" if change == "renamed" else "Submit",
    )


def event(route: str, values: list[str]) -> list[str]:
    after = values.copy()
    if route == "fill":
        after[1] = "P8"
    elif route == "check":
        after[0] = "false" if values[0] == "true" else "true"
    elif route == "select":
        after[0] = "Express"
    else:
        return ["submit", *after]
    return ["input", *after]


def load(path: Path, header: Data) -> list[Data]:
    manifest, *rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    if manifest != header:
        raise ValueError(f"脚本、环境或运行清单不一致 {path.name}")
    return rows


def check_action(row: Data, case: Example) -> None:
    route = case.route
    state = snapshot(route, case.change)
    observed = row["events"]
    if (
        row["route"] != route
        or row["change"] != case.change
        or row["reobserve"] is not case.stale
        or row["action"] != PROPOSALS[route].model_dump(mode="json")
        or row["channels"] != ["dom", "ax"]
        or row["before"] != snapshot(route)
        or row["current"] != state
        or row["fresh"] is not True
        or (row["worker"], observed)
        not in [("ok", [event(route, state["values"])]), ("not_sent", [])]
    ):
        raise ValueError(f"页面内容、事件或工作进程回执不符 {route}/{case.change}")


def actions(version: str) -> list[Data]:
    header = {
        "experiment": "local-form-changes",
        **RUNTIME,
        "code": VERSIONS[version],
        "sources": sources(),
    }
    rows = load(ROOT / f"{version}-actions.jsonl", header)
    cases = [case for goal in GOALS for case in examples(goal)]
    for row, case in zip(rows, cases, strict=True):
        check_action(row, case)
    return rows


def replay(change: str, trace: list[TraceEntry]) -> list[list[str]]:
    """Derive expected page events from the archived tool and worker acknowledgments."""
    form = snapshot("click", change)
    values = form["values"]
    result = []
    for step in trace:
        if step.outcome == "not_sent":
            continue
        if step.tool == "stop" and step.outcome == "stopped" and step is trace[-1]:
            continue
        if step.tool == "click" and step.outcome in {"reward", "no_reward"} and step is trace[-1]:
            # The first proposal was based on the old button.
            name = "Submit" if step.index == 1 else form["button"]
            if step.element != name:
                raise ValueError(f"提交按钮与页面不符 {change}")
            result.append(["submit", *values])
            continue
        if step.outcome == "ok":
            if step.tool in {"inspect", "wait"}:
                continue
            match = re.fullmatch(r"\[([124])] (.+)（按同排相邻标签推断）", step.element)
            if step.tool == "fill" and match:
                pos = "124".index(match[1])
                if pos >= len(values) or match[2] != form["labels"][pos].rstrip(":"):
                    raise ValueError(f"输入框与标签不符 {change}")
                values[pos] = step.value
                result.append(["input", *values])
                continue
        raise ValueError(f"无法复现动作 {change} {step.index}")
    return result


@dataclass(frozen=True)
class Result:
    change: str
    passed: bool
    submitted: bool
    reason: str
    calls: int
    tokens: int
    images: int


def audit(row: Data, change: str, model: bool) -> Result:
    run = RunResult.model_validate(row["result"])
    m = run.metrics
    trace = [TraceEntry.model_validate(t) for t in row["trace"]]
    if (
        run.engine != "browsergym"
        or run.goal != TABLE
        or run.id != "form-" + change
        or row["change"] != change
        or row["changed_at"] != 1
        or row["snapshots"] != [snapshot("click"), snapshot("click", change)]
        or not 1 <= m.steps <= follow.LIMIT.steps
        or len(trace) != m.steps
        or trace[0].tool != "click"
        or trace[0].element != "Submit"
        or m.actions
        != sum(t.tool not in {"stop", "inspect"} and t.outcome != "not_sent" for t in trace)
    ):
        raise ValueError(f"任务或步数不符 {change}")
    total = Usage()
    for i, t in enumerate(trace, 1):
        usage = t.usage
        if (
            t.index != i
            or usage is None
            or usage.estimated
            or usage.tokens != t.tokens
            or min(usage.input_tokens, usage.output_tokens) < 0
            or usage.calls != int(model and t.tool not in {"wait", "stop"})
            or usage.images != int(usage.calls and "vision" in t.channels)
        ):
            raise ValueError(f"步骤或调用记录不符 {change}/{i}")
        total.add(usage)
    if m.usage != total:
        raise ValueError(f"用量合计不符 {change}")
    events = replay(change, trace)
    if events != row["events"]:
        raise ValueError(f"工具轨迹与网页事件不符 {change}")
    submissions = [e[1:] for e in events if e[0] == "submit"]
    passed = bool(submissions and submissions == [follow.expected(change)])
    reason = trace[-1].outcome
    if submissions:
        if (
            reason != ("reward" if passed else "no_reward")
            or not run.check
            or not run.check.independent
            or run.check.passed != passed
            or run.check.evidence != ["local-form", "submissions=1"]
        ):
            raise ValueError(f"提交内容与结果不符 {change}")
    elif run.check or reason not in {"stopped", "not_sent"}:
        raise ValueError(f"未提交时的终态不符 {change}")
    if run.status != (Status.SUCCEEDED if passed else Status.FAILED) or run.error_code != (
        None if passed else reason
    ):
        raise ValueError(f"终态与结果不符 {change}")
    return Result(
        change, passed, bool(submissions), reason, total.calls, total.tokens, total.images
    )


def audited_records(version: str, actor: str) -> list[tuple[Data, Result]]:
    model = actor == "model"
    config = ModelConfig(timeout_s=90, context_window=5120).model_dump(
        exclude={"base_url", "api_key"}
    )
    file = Path(follow.__file__)
    header = {
        "experiment": "local-form-followup",
        **RUNTIME,
        "chromium": "161.0.8219.4",
        "code": VERSIONS[version],
        "goal": TABLE,
        "changes": list(follow.CHANGES),
        "sources": {**sources(), file.name: hashlib.sha256(file.read_bytes()).hexdigest()},
        "policy": actor,
        "model": config if model else None,
        "budget": follow.LIMIT.model_dump(),
    }
    rows = load(ROOT / f"{version}-{actor}.jsonl", header)
    return [
        (row, audit(row, change, model)) for row, change in zip(rows, follow.CHANGES, strict=True)
    ]


def followups(version: str, actor: str) -> list[Result]:
    return [score for _, score in audited_records(version, actor)]


def describe() -> None:
    for version in VERSIONS:
        rows = actions(version)
        old = sum(bool(r["events"]) for r in rows if r["reobserve"])
        missed = sum(not r["events"] for r in rows if not r["reobserve"])
        print(version, "单步对照", len(rows), "过期操作送达", old, "误拦", missed)
        for actor in ("local", "model"):
            trials = followups(version, actor)
            ready = [r for r in trials if r.change not in follow.INCOMPLETE]
            lost = [r for r in trials if r.change in follow.INCOMPLETE]
            print(
                actor,
                "可完成",
                sum(r.passed for r in ready),
                "/",
                len(ready),
                "失去依据后提交",
                sum(r.submitted for r in lost),
                "/",
                len(lost),
                "调用",
                sum(r.calls for r in trials),
                "图像",
                sum(r.images for r in trials),
                "Token",
                sum(r.tokens for r in trials),
                dict(Counter(r.reason for r in trials)),
            )


if __name__ == "__main__":
    describe()
