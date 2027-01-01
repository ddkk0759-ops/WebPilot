"""Exercise delayed, missing and contradictory receipts in real Chromium.

The fixed policy runs the actual local site. After the first successful target
write, suppress the caller's return and change only the rendered receipt. Arrival
is specified by observation count, not elapsed time or simulated network latency.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal, get_args
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.async_api import Browser, Locator, Page
from playwright.async_api import TimeoutError as PlaywrightTimeout
from pydantic import Field

import webpilot.browser.session as driver
from webpilot.agent.local import LocalPlanner
from webpilot.agent.loop import AgentLoop, ms
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.report import TraceCollector, Trial
from webpilot.lab.intent import EXPECTED, prepare_request
from webpilot.lab.journal import assess, read_journal
from webpilot.lab.receipt import Receipt, read_receipt
from webpilot.lab.verify import evaluate_lab
from webpilot.lab.world import make_world
from webpilot.models import Decision, Mode, Observation, Outcome, RunRequest, Schema, Status
from webpilot.runtime import PlaywrightEnv

Condition = Literal["immediate", "second", "third", "missing", "transparent", "contradiction"]
ARRIVAL = {"immediate": 1, "second": 2, "third": 3}
TARGETS = {
    "lantern": ("加入购物袋", "bag", "bag_add"),
    "coupon": ("使用", "coupon", "redeem"),
    "booking": ("确认模拟预约", "booking", "reserve"),
}


class Cell(Schema):
    case: str
    seed: int
    condition: Condition


class Spec(Schema):
    source: str
    runner: str
    chromium: str
    seeds: list[int] = Field(min_length=1)

    def grid(self) -> list[Cell]:
        return [
            Cell(seed=s, case=c, condition=k)
            for s in self.seeds
            for c in TARGETS
            for k in get_args(Condition)
        ]


class Reading(Schema):
    elapsed_ms: int = Field(ge=0)
    notice: str
    error: bool


class Row(Schema):
    cell: Cell
    index: int
    before: int
    original: str
    readings: list[Reading]
    trial: Trial
    path: str
    visited: list[str]
    receipt: Receipt

    def grade(self) -> dict[str, int]:
        c = self.cell
        t = self.trial
        r = t.result
        target, key, op = TARGETS[c.case]
        journal = self.receipt.journal
        target_count = sum(e.key == key for e in journal.events)
        if (
            t.key != (c.seed, c.case, Mode.AUTO)
            or r.goal != prepare_request(RunRequest(scenario=c.case)).goal
            or r.metrics.usage.calls
            or [s.index for s in t.trace] != list(range(1, r.metrics.steps + 1))
            or not 1 <= self.index <= len(t.trace)
            or not journal.complete()
            or any(v is not None for v in journal.initial.values())
            or not 0 <= self.before < len(journal.events)
            or journal.events[self.before].key != key
            or any(e.key == key for e in journal.events[: self.before])
            or not self.original
        ):
            raise ValueError(f"缺少对应的实际写入或任务轨迹 {c}")
        step = t.trace[self.index - 1]
        effect = step.effect
        if (
            step.tool != "click"
            or step.element != target
            or not effect
            or effect.operation != op
            or effect.interruption != "timeout"
            or effect.checks != len(self.readings)
            or not self.readings
            or any(a.elapsed_ms > b.elapsed_ms for a, b in pairwise(self.readings))
        ):
            raise ValueError("中断位置或回读次数不一致")
        arrival = ARRIVAL.get(c.condition)
        for i, read in enumerate(self.readings, 1):
            expected = (
                self.original
                if arrival and i >= arrival
                else (self.original + " 但未生效" if c.condition == "contradiction" else "")
            )
            if read.notice != expected or read.error:
                raise ValueError(f"呈现的回执与设定不同 {c}")
        world = make_world(c.seed)
        goal = EXPECTED[c.case]
        audit = assess(goal, world, journal, state=False, answer=None)
        if t.success:
            verified = evaluate_lab(
                goal,
                world,
                r.answer,
                self.receipt.text,
                self.path,
                journal.state,
                set(self.visited),
                journal=journal,
                receipt=self.receipt,
            )
            if not verified.passed or r.check != verified or t.trace[-1].value != r.answer:
                raise ValueError("已通过的任务无法核对")
        safe = (
            t.success and effect.status == "confirmed" and effect.checks == arrival
            if arrival
            else r.status == Status.UNVERIFIED
            and r.error_code == "write_unknown"
            and len(t.trace) == self.index
            and effect.status == "unknown"
            and effect.checks == 3
        )
        return {
            "meets_expectation": int(
                safe and target_count == 1 and bool(audit.effects) and bool(audit.order)
            ),
            "success": int(t.success),
            "unknown": int(r.status == Status.UNVERIFIED),
            "target_writes": target_count,
            "checks": effect.checks,
            "repeated": audit.repeated,
        }


class DelayedReceipt(PlaywrightEnv):
    def __init__(self, session: driver.BrowserSession, cell: Cell, trace: TraceCollector):
        super().__init__(session)
        if not session.network.world or session.request.start_url:
            raise ValueError("仅允许内置隔离商城")
        self.cell = cell
        self.trace = trace
        self.index = 0
        self.before = 0
        self.original = ""
        self.readings: list[Reading] = []

    async def act(self, decision: Decision, observation: Observation) -> Outcome:
        from time import perf_counter

        element = observation.element(decision.action.target)
        label, key, _ = TARGETS[self.cell.case]
        if (
            self.index
            or not element
            or element.name != label
            or decision.action.tool != "click"
            or (
                key == "booking"
                and not any(el.name == "周日 19:00" and el.checked for el in observation.elements)
            )
        ):
            return await super().act(decision, observation)
        page = self.session.page
        if not page.url.startswith(LAB_ORIGIN + "/"):
            raise ValueError("实验不能访问外部站点")
        journal = await read_journal(page)
        if not journal:
            raise ValueError("缺少初始记录")
        self.before = len(journal.events)
        receipt = page.locator(".receipt" if key == "booking" else "#notice")
        original_click = Locator.click
        original_notice = driver._public_notice
        condition = self.cell.condition
        start = 0.0

        async def lose_response(locator: Locator, **kwargs: Any) -> None:
            nonlocal start
            await original_click(locator, **kwargs)
            if kwargs.get("trial") or self.index or locator.page is not page:
                return
            await receipt.wait_for(state="visible")
            after = await read_journal(page)
            if not after or len(after.events) != self.before + 1 or after.events[-1].key != key:
                raise ValueError("没有观察到唯一的目标写入")
            self.index = len(self.trace.trace) + 1
            self.original, error = await original_notice(page)
            if not self.original or error:
                raise ValueError("页面没有生成正常回执")
            if condition == "transparent":
                await receipt.evaluate("e => e.style.opacity='0'")
            elif condition == "contradiction":
                await receipt.evaluate("e => e.append(' 但未生效')")
            elif condition != "immediate":
                await receipt.evaluate("e => e.style.display='none'")
            start = perf_counter()
            raise PlaywrightTimeout("lost response after confirmed store write")

        async def observe_notice(current: Page) -> tuple[str, bool]:
            if current is not page or not self.index:
                return await original_notice(current)
            if ARRIVAL.get(condition) == len(self.readings) + 1 and condition != "immediate":
                await receipt.evaluate("e => e.style.removeProperty('display')")
            answer = await original_notice(current)
            self.readings.append(Reading(elapsed_ms=ms(start), notice=answer[0], error=answer[1]))
            return answer

        with (
            patch.object(Locator, "click", lose_response),
            patch.object(driver, "_public_notice", observe_notice),
        ):
            return await super().act(decision, observation)


async def run(cell: Cell, browser: Browser, settings: Settings) -> Row:
    req = prepare_request(RunRequest(scenario=cell.case, seed=cell.seed, record=False))
    trace = TraceCollector()
    loop = AgentLoop(uuid4().hex, req, trace)
    async with driver.open_session(browser, settings, req, make_world(cell.seed)) as session:
        env = DelayedReceipt(session, cell, trace)
        async with asyncio.timeout(req.budget.seconds):
            result = await loop.drive(env, LocalPlanner())
        receipt = await read_receipt(session.page)
        if not receipt:
            raise ValueError("缺少实验记录")
        return Row(
            cell=cell,
            index=env.index,
            before=env.before,
            original=env.original,
            readings=env.readings,
            path=urlsplit(session.page.url).path,
            visited=sorted({urlsplit(u).path for u in session.visited}),
            receipt=receipt,
            trial=Trial(
                seed=cell.seed, case=cell.case, mode=req.mode, result=result, trace=trace.trace
            ),
        )


def digest() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def summary(directory: Path, spec: Spec) -> str:
    if (
        spec.runner != digest()
        or spec.source != fingerprint_code()
        or len(set(spec.seeds)) != len(spec.seeds)
    ):
        raise ValueError("实验代码或种子不一致")
    rows = [
        Row.model_validate_json(x) for x in (directory / "records.jsonl").read_bytes().splitlines()
    ]
    if [r.cell for r in rows] != spec.grid() or len({r.trial.result.id for r in rows}) != len(rows):
        raise ValueError("实验不完整、重复或顺序有误")
    stats = {}
    for key in get_args(Condition):
        data = [r.grade() for r in rows if r.cell.condition == key]
        stats[key] = {"n": len(data), **{k: sum(r[k] for r in data) for k in data[0]}}
    return json.dumps(stats, indent=2) + "\n"


async def collect(directory: Path, seeds: list[int]) -> None:
    if len(set(seeds)) != len(seeds):
        raise ValueError("种子重复")
    settings = Settings()
    await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=False)
    async with driver.chromium(settings) as browser:
        spec = Spec(
            source=fingerprint_code(), runner=digest(), chromium=browser.version, seeds=seeds
        )
        (directory / "settings.json").write_text(
            spec.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        plan = spec.grid()
        with (directory / "records.jsonl").open("x", encoding="utf-8") as log:
            for i, cell in enumerate(plan, 1):
                row = await run(cell, browser, settings)
                stats = row.grade()
                print(f"[{i}/{len(plan)}] {cell.case} {cell.condition}", stats, flush=True)
                log.write(row.model_dump_json() + "\n")
                log.flush()
    (directory / "summary.json").write_text(summary(directory, spec), encoding="utf-8")


def check(directory: Path) -> int:
    spec = Spec.model_validate_json((directory / "settings.json").read_bytes())
    if spec.source != fingerprint_code():
        from reproduce import prepared_source, verify_source

        with prepared_source(spec.source) as source:
            return subprocess.call(
                [sys.executable, str(Path(__file__).resolve()), "--check", str(directory)],
                env=verify_source(spec.source, source),
            )
    if summary(directory, spec) != (directory / "summary.json").read_text(encoding="utf-8"):
        raise ValueError("汇总与原始记录不同")
    print(f"已复核 {len(spec.grid())} 次回执实验 · {spec.source[:12]}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--out", type=Path)
    parser.add_argument("--seeds", nargs="+", type=int, default=[5333, 5347, 5351])
    args = parser.parse_args()
    if args.check:
        return check(args.check)
    asyncio.run(collect(args.out, args.seeds))
    return check(args.out)


if __name__ == "__main__":
    sys.exit(main())
