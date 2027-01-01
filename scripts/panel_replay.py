"""Reopen a task and follow recorded clicks by visible name. No model or hidden DOM."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from panel_results import ROOT, Split, compare, sent_click
from pydantic import Field

from webpilot.eval.gym import GymEnv, check_gym
from webpilot.eval.miniwob import PANEL_TASKS, PANELS_SHA256, fixture_digest
from webpilot.eval.report import TraceEntry, Trial
from webpilot.models import Action, Decision, Mode, Observation, Schema, Tool


class View(Schema):
    opened: str | None
    links: list[str]


class Record(Schema):
    run: str
    case: str
    seed: int
    headings: list[str] = Field(min_length=2, max_length=8)
    before: list[View]
    reward: int | None = Field(ge=0, le=1)


def snapshot(obs: Observation) -> tuple[list[str], View]:
    # A selected tab can have zero links (e.g. dev 217). Preserve the
    # observation even when it is too sparse to recommend an action.
    headers = [el for el in obs.elements if el.role == "tab" and el.panel_active is not None]
    if (
        "dom" not in obs.channels
        or not 2 <= len(headers) <= 8
        or sum(bool(el.panel_active) for el in headers) > 1
        or any(not el.visible or el.disabled or not el.name for el in obs.elements)
        or any(el.role != "link" and el not in headers for el in obs.elements)
    ):
        raise ValueError("无法从已显示的控件确认唯一的区域组")
    active = next((h.name for h in headers if h.panel_active), None)
    links = [e.name for e in obs.elements if e.role == "link"]
    return [h.name for h in headers], View(opened=active, links=links)


def skip(step: TraceEntry) -> bool:
    if step.outcome in {"loop", "precondition", "invalid_decision", "stopped"}:
        return True
    if step.tool == "tab" and step.outcome == "gym_action":
        # This adapter cannot translate the browser-level tab tool.
        return True
    if step.tool == "inspect" and step.outcome == "ok":
        return True
    if sent_click(step):
        return False
    raise ValueError(f"需要单独核实该操作 {step.index} {step.tool} {step.outcome}")


def verify(row: Trial, record: Record) -> None:
    headers = record.headings
    if (
        (record.run, record.case, record.seed) != (row.result.id, row.case, row.seed)
        or len(record.before) != len(row.trace)
        or len(set(headers)) != len(headers)
        or not all(headers)
    ):
        raise ValueError(f"复查记录与任务不符 {row.key}")
    accordion = row.case.startswith("click-collapsible")
    expected: str | None = None if accordion else headers[0]
    previous: dict[str, list[str]] = {}
    for step, view in zip(row.trace, record.before, strict=True):
        if (
            view.opened != expected
            or (view.opened is None and view.links)
            or any(not link or link in headers for link in view.links)
            or (expected and previous.setdefault(expected, view.links) != view.links)
        ):
            raise ValueError(f"操作前区域或可见链接不符 {row.key} {step.index}")
        if skip(step):
            continue
        if step.element in headers and step.outcome == "ok":
            expected = None if accordion and expected == step.element else step.element
        elif not (
            view.links.count(step.element) == 1
            and step.outcome in {"reward", "no_reward"}
            and step.index == len(row.trace)
        ):
            raise ValueError(f"找不到唯一的已执行操作 {row.key} {step.index}")
    check = row.result.check
    if record.reward != (int(check.passed) if check is not None else None):
        raise ValueError(f"环境奖励不一致 {row.key}")


async def replay(row: Trial) -> Record:
    env = GymEnv(row.case, row.seed, Mode.AUTO, False)
    try:
        async with asyncio.timeout(120):
            goal = await env.start()
            if goal != row.result.goal:
                raise ValueError(f"重置后的指令不同 {row.key}")
            before = []
            headings: list[str] = []
            for step in row.trace:
                obs = await env.observe(goal)
                names, state = snapshot(obs)
                if headings and headings != names:
                    raise ValueError(f"区域列表已改变 {row.key}")
                headings = names
                before.append(state)
                if skip(step):
                    continue
                # The public trace stores the chosen name, not a browser ID.
                matches = [e for e in obs.elements if e.name == step.element]
                if len(matches) != 1:
                    raise ValueError(f"无法按可见名称重放 {row.key} {step.index}")
                proposal = Decision(
                    intent="核对已记录的点击", action=Action(tool=Tool.CLICK, target=matches[0].id)
                )
                outcome = await env.act(proposal, obs)
                if not outcome.ok or (env.terminal() and step.index != len(row.trace)):
                    raise ValueError(f"点击结果或终止位置不同 {row.key} {step.index}")
            end = env.terminal()
            if end != row.result.check:
                raise ValueError(f"独立奖励与记录不符 {row.key}")
            record = Record(
                run=row.result.id,
                case=row.case,
                seed=row.seed,
                headings=headings,
                before=before,
                reward=int(end.passed) if end else None,
            )
            verify(row, record)
            return record
    finally:
        await env.close()


def load(rows: list[Trial], path: Path, *, partial: bool = False) -> list[Record]:
    records = [Record.model_validate_json(line) for line in path.read_bytes().splitlines()]
    if len(records) > len(rows) or (not partial and len(records) != len(rows)):
        raise ValueError(f"任务数量与记录不同 {path.name}")
    for row, record in zip(rows[: len(records)], records, strict=True):
        verify(row, record)
    return records


def capture(rows: list[Trial], path: Path, resume: bool) -> None:
    if fixture_digest(check_gym(PANEL_TASKS), PANEL_TASKS) != PANELS_SHA256:
        raise ValueError("请使用配套的 MiniWoB++ 网页和资源")
    done = len(load(rows, path, partial=True)) if resume else 0
    with asyncio.Runner() as runner, path.open("a" if resume else "x", encoding="utf-8") as output:
        for row in rows[done:]:
            record = runner.run(replay(row))
            output.write(record.model_dump_json() + "\n")
            output.flush()
            print(row.seed, row.case, len(record.before), record.reward, flush=True)
    load(rows, path)


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--dev", action="store_true")
    cli.add_argument("--capture", type=Path, help="重放已记录的点击，逐次写入新文件")
    cli.add_argument("--resume", action="store_true")
    options = cli.parse_args()
    split: Split = "dev" if options.dev else "holdout"
    rows = [trial for report in compare(split).values() for trial in report.trials]
    if options.capture:
        capture(rows, options.capture, options.resume)
    elif options.resume:
        cli.error("--resume 需要 --capture 和此前生成的文件")
    else:
        records = load(rows, ROOT / f"views-{split}.jsonl")
        print(split, len(records), "次浏览器复查，", sum(len(r.before) for r in records), "步")


if __name__ == "__main__":
    main()
