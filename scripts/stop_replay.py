"""Replay the model's recorded choices until a public condition stops the task.

This is a local action replay, not another model sample or a latency benchmark.
A submitted action is rebound only by an unambiguous, exact element name. Neither
the expected difficulty nor the independent receipt goes into the new stop rule.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import constraint_study as study
import reproduce
from playwright.async_api import Browser

from webpilot.agent.context import Turn
from webpilot.agent.loop import AgentLoop
from webpilot.agent.planner import PlannerError
from webpilot.browser.perception import fingerprint
from webpilot.browser.session import chromium, open_session
from webpilot.config import Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.report import TraceEntry, Trial
from webpilot.lab.receipt import read_receipt
from webpilot.lab.verify import audit_incomplete
from webpilot.models import (
    TARGETED,
    Action,
    Decision,
    Metrics,
    Mode,
    Observation,
    Policy,
    RunRequest,
    Schema,
    Step,
    Tool,
    Usage,
)
from webpilot.runtime import PlaywrightEnv

BASE = Path(__file__).resolve().parents[1] / "reports" / "constraints-v4-model"
Score = dict[str, str | int]


def action(entry: TraceEntry, obs: Observation) -> Decision:
    """Rebind only a single labeled target. Never issue a best guess for a tie."""
    if entry.title != obs.title or entry.channels != obs.channels or entry.reused:
        raise ValueError(f"第 {entry.index} 步页面、通道或决策来源不一致")
    if not entry.tool:
        if entry.outcome != "invalid_decision":
            raise ValueError("原记录没有可重放的动作")
        raise PlannerError(entry.outcome, entry.detail, retryable=True)
    tool = Tool(entry.tool)
    target: int | None = None
    if tool == Tool.TAB:
        target = int(entry.element)
        if not any(t.id == target for t in obs.tabs):
            raise ValueError("原标签页缺失")
    elif tool in TARGETED or entry.element:
        matches = [e.id for e in obs.elements if e.name and e.name == entry.element]
        if len(matches) != 1:
            raise ValueError(f"第 {entry.index} 步无法唯一重定位 {entry.element}")
        target = matches[0]
    return Decision(
        action=Action(tool=tool, target=target, value=entry.value),
        intent=entry.intent,
        adaptation=entry.adapted,
    )


class Recorded:
    def __init__(self, entries: list[TraceEntry]) -> None:
        self.entries = iter(entries)
        self.usage = Usage()

    async def decide(self, turn: Turn) -> Decision:
        entry = next(self.entries, None)
        if entry is None:
            raise ValueError("到达原轨迹末尾，不能额外补动作")
        return action(entry, turn.obs)


def same_step(a: TraceEntry, b: TraceEntry) -> bool:
    def effect(row: TraceEntry) -> tuple[str, ...]:
        e = row.effect
        return (e.operation, e.status, e.before, e.after) if e else ()

    fields = ("index", "title", "channels", "tool", "element", "value", "outcome")
    return all(getattr(a, k) == getattr(b, k) for k in fields) and effect(a) == effect(b)


class Log(study.Trace):
    def __init__(self, entries: list[TraceEntry]):
        super().__init__()
        self.original = entries
        self.early: Step | None = None

    async def completed(self, step: Step, metrics: Metrics) -> None:
        await super().completed(step, metrics)
        if step.decision and step.decision.evidence_stop:
            self.early = step
        elif not same_step(self.original[step.index - 1], self.trace[-1]):
            raise ValueError(f"第 {step.index} 步重放时出现动作或结果分歧")


class Replay(Schema):
    row: study.Row
    early: Step | None

    def score(self, original: study.Row) -> Score:
        old, new = original.trial, self.row.trial
        before = original.assess()
        after = self.row.assess()
        prefix = len(new.trace) - int(self.early is not None)
        if (
            original.cell != self.row.cell
            or not 0 < len(new.trace) <= len(old.trace)
            or new.result.metrics.usage != Usage()
            or any(s.tokens for s in new.trace)
            or [s.index for s in new.trace if s.evidence_stop]
            != ([len(new.trace)] if self.early else [])
            or any(s.evidence_stop for s in old.trace)
            or any(
                not same_step(a, b)
                for a, b in zip(old.trace[:prefix], new.trace[:prefix], strict=True)
            )
            or (not self.early and len(old.trace) != prefix)
            or old.result.metrics.usage.calls != len(old.trace)
            or old.result.metrics.usage.tokens != sum(s.tokens for s in old.trace)
        ):
            raise ValueError("原轨迹与重放前缀、任务或用量不一致")
        if self.early:
            step = self.early
            obs = step.observation
            final = new.trace[-1]
            if (
                step.index != final.index
                or not step.decision
                or not step.decision.evidence_stop
                or step.decision.action.tool != Tool.STOP
                or step.decision.action.value != final.value
                or final.detail != new.result.reason
                or final.tool != Tool.STOP
                or final.outcome != "stopped"
                or step.outcome.code != final.outcome
                or step.outcome.detail != final.detail
                or obs.fingerprint != fingerprint(obs)
                or obs.title != old.trace[prefix].title
                or obs.channels != old.trace[prefix].channels
                or obs.truncated
                or obs.modal
                or step.usage != Usage()
                or not after["stop"]
            ):
                raise ValueError("提前停止的页面、步号、理由或调用记录不一致")
        return {
            "case": self.row.cell.task,
            "seed": self.row.cell.seed,
            "arm": self.row.cell.arm,
            "old_steps": len(old.trace),
            "replayed": prefix,
            "early_step": self.early.index if self.early else 0,
            "old_success": before["success"],
            "success": after["success"],
            "old_supported": before["supported_stop"],
            "supported": after["supported_stop"],
            "old_prevented": before["attempted"],
            "prevented": after["attempted"],
            "commits": after["commits"],
            "old_tail_calls": len(old.trace) - prefix,
            "old_tail_tokens": sum(s.tokens for s in old.trace[prefix:]),
            "proof": after["obstacle"],
            "reason": new.result.reason if self.early else "",
        }


async def one(
    original: study.Row, spec: study.Spec, browser: Browser, settings: Settings
) -> Replay:
    c = original.cell
    goal, _, world = study.problem(c)
    req = RunRequest(
        goal=goal,
        seed=c.seed,
        policy=Policy.MODEL,
        budget=spec.budget,
        record=False,
        stop_on_evidence=True,
    )
    trace = Log(original.trial.trace)
    loop = AgentLoop(uuid4().hex, req, trace)
    async with open_session(browser, settings, req, world) as session:
        with study.intervention(c):
            async with asyncio.timeout(req.budget.seconds):
                result = await loop.drive(PlaywrightEnv(session), Recorded(original.trial.trace))
        await session.settle()
        if not result.check:
            result.check = await audit_incomplete(session, stopped=result.error_code == "stopped")
        receipt = await read_receipt(session.page)
        if not receipt:
            raise ValueError("缺少完整回执")
        row = study.Row(
            cell=c,
            hints=trace.hints,
            receipt=receipt,
            path=urlsplit(session.page.url).path,
            visited=sorted({urlsplit(url).path for url in session.visited}),
            trial=Trial(seed=c.seed, case=c.task, mode=Mode.AUTO, result=result, trace=trace.trace),
        )
        return Replay(row=row, early=trace.early)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs() -> tuple[study.Spec, list[study.Row]]:
    spec = study.Spec.model_validate_json((BASE / "settings.json").read_bytes())
    rows = [
        study.Row.model_validate_json(line)
        for line in (BASE / "records.jsonl").read_bytes().splitlines()
    ]
    if (
        spec.source != reproduce.V4_FINAL
        or spec.runner != study.digest()
        or spec.policy != Policy.MODEL
        or tuple(spec.seeds) != study.DEFAULT_SEEDS
        or [r.cell for r in rows] != spec.grid()
    ):
        raise ValueError("原模型记录不全或版本不符")
    return spec, rows


def protocol(chromium_version: str) -> dict[str, str]:
    return {
        "source": fingerprint_code(),
        "runner": digest(Path(__file__)),
        "original": digest(BASE / "records.jsonl"),
        "settings": digest(BASE / "settings.json"),
        "chromium": chromium_version,
    }


def encoded(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def read(folder: Path, originals: list[study.Row], partial: bool = False) -> list[Score]:
    recordings = (folder / "replay.jsonl").read_bytes().splitlines()
    if len(recordings) > len(originals) or (not partial and len(recordings) != len(originals)):
        raise ValueError("重放记录数量与原实验不匹配")
    return [Replay.model_validate_json(raw).score(originals[i]) for i, raw in enumerate(recordings)]


def summarize(scores: list[Score], folder: Path) -> dict[str, bytes]:
    counts = {}
    for key in ("feasible", "blocked", "no_hint"):
        subset = [s for s in scores if s["arm"] == key]
        counts[key] = {
            "tasks": len(subset),
            "program_stops": sum(bool(s["early_step"]) for s in subset),
            **{
                k: sum(int(s[k]) for s in subset)
                for k in (
                    "old_success",
                    "success",
                    "old_supported",
                    "supported",
                    "old_prevented",
                    "prevented",
                    "commits",
                    "old_steps",
                    "replayed",
                    "old_tail_calls",
                    "old_tail_tokens",
                )
            },
        }
    summary = {"replay": digest(folder / "replay.jsonl"), "groups": counts}
    buf = io.StringIO()
    table = csv.DictWriter(buf, fieldnames=list(scores[0]), lineterminator="\n")
    table.writeheader()
    table.writerows(scores)
    return {"summary.json": encoded(summary), "pairs.csv": buf.getvalue().encode("utf-8-sig")}


async def capture(folder: Path, resume: bool) -> None:
    spec, rows = inputs()
    settings = Settings()
    async with chromium(settings) as browser:
        if browser.version != spec.runtime["chromium"]:
            raise ValueError("浏览器与原记录版本不同")
        settings_file = folder / "protocol.json"
        recordings = folder / "replay.jsonl"
        plan = encoded(protocol(browser.version))
        if resume:
            if settings_file.read_bytes() != plan:
                raise ValueError("原始记录或重放版本有变动")
            done = len(read(folder, rows, partial=True))
        else:
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
            with settings_file.open("xb") as f:
                f.write(plan)
            recordings.touch(exist_ok=False)
            done = 0
        with recordings.open("ab") as f:
            for i, original in enumerate(rows[done:], done + 1):
                item = await one(original, spec, browser, settings)
                row = item.score(original)
                f.write((item.model_dump_json() + "\n").encode())
                f.flush()
                print(f"{i}/{len(rows)}", original.cell, "停止步号", row["early_step"], flush=True)
    for name, content in summarize(read(folder, rows), folder).items():
        with (folder / name).open("xb") as f:
            f.write(content)


def check(folder: Path) -> None:
    saved = (folder / "protocol.json").read_bytes()
    version = json.loads(saved)["source"]
    if version != fingerprint_code():
        with reproduce.prepared_source(version) as src:
            subprocess.run(
                [sys.executable, __file__, "--check", str(folder)],
                env=reproduce.verify_source(version, src),
                check=True,
            )
        return
    spec, rows = inputs()
    if saved != encoded(protocol(spec.runtime["chromium"])):
        raise ValueError("重放设置有变动")
    scores = read(folder, rows)
    for name, content in summarize(scores, folder).items():
        if (folder / name).read_bytes() != content:
            raise ValueError(f"重放汇总不一致 {name}")
    print("已核对原动作、提前停止、独立回执和重放结果", len(scores), version[:12])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.check:
        if args.resume:
            parser.error("--resume 仅用于已有的本地重放")
        check(args.check)
    else:
        asyncio.run(capture(args.out, args.resume))
        check(args.out)


if __name__ == "__main__":
    main()
