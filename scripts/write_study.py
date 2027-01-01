"""Paired, repeated write-recovery study, only on the in-process simulated store.

Both arms use the same prompt, model, preconditions in the agent loop and final
evaluator. Only the action-side WriteGuard and its receipt protocol are switched.
A lost control response is injected *after* the store recorded the real write.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Literal
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from playwright.async_api import Browser, Locator
from playwright.async_api import TimeoutError as PlaywrightTimeout
from pydantic import Field, model_validator

from webpilot.agent.local import LocalPlanner
from webpilot.agent.loop import AgentLoop
from webpilot.agent.model import ModelPlanner
from webpilot.agent.planner import Planner
from webpilot.browser.session import BrowserSession, chromium, open_session
from webpilot.config import LAB_ORIGIN, LOCAL_MODEL_URL, ModelConfig, Settings
from webpilot.eval.benchmark import metadata
from webpilot.eval.report import Experiment, Manifest, TraceCollector, Trial
from webpilot.lab.intent import EXPECTED, prepare_request
from webpilot.lab.journal import Journal, read_journal
from webpilot.lab.scenarios import SCENARIOS
from webpilot.lab.verify import evaluate_lab
from webpilot.lab.world import make_world
from webpilot.models import (
    Check,
    Decision,
    Mode,
    Observation,
    Outcome,
    Policy,
    RunRequest,
    Schema,
    Status,
    Tool,
)
from webpilot.runtime import PlaywrightEnv

Condition = Literal["normal", "before", "after"]
Arm = Literal["control", "guarded"]
CONDITIONS: tuple[Condition, ...] = ("normal", "before", "after")
ARMS: tuple[Arm, ...] = ("control", "guarded")
CASES = ("backpack", "color", "booking")
DEFAULT_SEEDS = (2107, 2113, 2129)


class Cell(Schema):
    seed: int
    case: str
    repeat: int
    condition: Condition
    arm: Arm


class Protocol(Schema):
    manifest: Manifest
    repeats: int = Field(ge=1, le=20)
    runner_sha256: str
    schema_version: Literal[1] = 1

    def grid(self) -> list[Cell]:
        exp = self.manifest.experiment
        cells: list[Cell] = []
        for repeat in range(self.repeats):
            for i, seed in enumerate(exp.seeds):
                for j, case in enumerate(exp.cases):
                    shift = (repeat + i + j) % len(CONDITIONS)
                    for k, condition in enumerate(CONDITIONS[shift:] + CONDITIONS[:shift]):
                        for arm in ARMS if (i + j + k + repeat) % 2 == 0 else ARMS[::-1]:
                            cells.append(
                                Cell(
                                    seed=seed,
                                    case=case,
                                    repeat=repeat + 1,
                                    condition=condition,
                                    arm=arm,
                                )
                            )
        return cells


class Injection(Schema):
    # The number of journaled mutations immediately before and at the interruption.
    index: int = Field(ge=1)
    key: Literal["bag", "booking"]
    prior: int = Field(ge=0)
    at_fault: int = Field(ge=0)


class Record(Schema):
    cell: Cell
    injection: Injection | None
    trial: Trial
    journal: Journal
    page_text: str
    path: str
    visited: list[str]

    def grade(self, *, strict: bool = True) -> Check:
        # A correct terminal state alone is not a submitted answer. For runs with
        # no finish, this still computes the process and terminal state dimensions.
        last = self.trial.trace[-1] if self.trial.trace else None
        answer = last.value if last and last.tool == "finish" else ""
        return evaluate_lab(
            EXPECTED[self.cell.case],
            make_world(self.cell.seed),
            answer,
            self.page_text,
            self.path,
            self.journal.state,
            set(self.visited),
            journal=self.journal if strict else None,
        )

    @model_validator(mode="after")
    def validate_record(self) -> Record:
        t, c = self.trial, self.cell
        if c.case not in CASES or not t.result.status.terminal or t.result.engine != "playwright":
            raise ValueError("实验任务、执行引擎或终态无效")
        if t.key != (c.seed, c.case, Mode.AUTO) or t.result.goal != SCENARIOS[c.case].goal:
            raise ValueError("任务与实验计划不一致")
        if not self.journal.complete() or any(v is not None for v in self.journal.initial.values()):
            raise ValueError("模拟商城的初态或记录不完整")
        if self.injection:
            fault = self.injection
            if c.condition == "normal" or fault.index > len(t.trace):
                raise ValueError("故障与实验条件不一致")
            if fault.key != ("booking" if c.case == "booking" else "bag"):
                raise ValueError("故障作用在错误的业务写入")
            if fault.at_fault != fault.prior + int(c.condition == "after"):
                raise ValueError("注入时刻与写入记录不一致")
            if fault.at_fault > len(self.journal.events):
                raise ValueError("注入没有对应的写入事件")
            if c.condition == "after" and self.journal.events[fault.prior].key != fault.key:
                raise ValueError("写入后故障未命中目标事件")
            step = t.trace[fault.index - 1]
            if step.tool not in {"click", "press"} or step.element != (
                "确认模拟预约" if c.case == "booking" else "加入购物袋"
            ):
                raise ValueError("预定步骤不属于可注入的动作")
            if c.arm == "control" and step.outcome != "action_timeout":
                raise ValueError("对照组没有收到设定的超时")
            if c.arm == "guarded" and (not step.effect or step.effect.interruption != "timeout"):
                raise ValueError("处理组没有记录中断")
        if c.arm == "control" and any(step.effect for step in t.trace):
            raise ValueError("对照组不应启用写入保护")
        if [s.index for s in t.trace] != list(range(1, t.result.metrics.steps + 1)):
            raise ValueError("决策序号缺失")
        charged = t.result.metrics.usage.tokens
        recorded = sum(s.tokens for s in t.trace)
        if recorded > charged or (t.result.status != Status.TIMEOUT and recorded != charged):
            raise ValueError("逐步用量与总用量不符")
        if t.success and (
            not t.trace or t.trace[-1].tool != "finish" or t.trace[-1].value != t.result.answer
        ):
            raise ValueError("成功标记没有对应的最终回答")
        if t.result.check is not None and self.grade() != t.result.check:
            raise ValueError("最终回执与独立复核不符")
        if t.success != (t.result.status == Status.SUCCEEDED):
            raise ValueError("成功状态缺少通过的验收记录")
        return self


class FaultEnvironment(PlaywrightEnv):
    """Simulate a transport timeout, without mutating the store or planner output."""

    def __init__(self, session: BrowserSession, cell: Cell, trace: TraceCollector):
        super().__init__(session)
        if session.network.world is None or session.request.start_url:
            raise ValueError("只允许隔离商城对照")
        self.cell = cell
        self.trace = trace
        self.injection: Injection | None = None
        if cell.arm == "control":
            # This knob exists only in the offline experiment, never in a task or API.
            session._writes = None

    async def act(self, decision: Decision, observation: Observation) -> Outcome:
        action = decision.action
        el = observation.element(action.target)
        if (
            self.injection
            or self.cell.condition == "normal"
            or not el
            or action.tool not in {Tool.CLICK, Tool.PRESS}
            or (action.tool == Tool.PRESS and action.value not in {"Enter", "Space"})
        ):
            return await super().act(decision, observation)
        booking = self.cell.case == "booking"
        key: Literal["bag", "booking"] = "booking" if booking else "bag"
        if el.name != ("确认模拟预约" if booking else "加入购物袋"):
            return await super().act(decision, observation)
        if booking and not any(e.name == "周日 19:00" and e.checked for e in observation.elements):
            # Preserve the site's normal Saturday rejection in both arms.
            return await super().act(decision, observation)
        page = self.session.page
        if not page.url.startswith(LAB_ORIGIN + "/"):
            raise ValueError("实验不允许访问外部页面")
        prior = await read_journal(page)
        if not prior:
            raise ValueError("故障前记录缺失")
        start = len(prior.events)
        method = action.tool.value
        original = getattr(Locator, method)

        async def intercept(locator: Locator, *args: Any, **kwargs: Any) -> None:
            if locator.page is not page or self.injection:
                await original(locator, *args, **kwargs)
                return
            if self.cell.condition == "before":
                # With a guarded click, the first call is the actionability trial.
                # In the control it is the click. In both cases no event is sent.
                current = await read_journal(page)
                if current != prior:
                    raise ValueError("动作分发前已经出现意外写入")
                self.injection = Injection(
                    index=len(self.trace.trace) + 1, key=key, prior=start, at_fault=start
                )
                raise PlaywrightTimeout("fault before dispatch")
            await original(locator, *args, **kwargs)
            if kwargs.get("trial"):
                return
            if booking:
                await page.locator(".receipt, #notice.error").first.wait_for(state="visible")
            current = await read_journal(page)
            if not current:
                raise ValueError("操作后记录缺失")
            if len(current.events) == start:
                return  # A genuine rejection is not a lost successful response.
            if len(current.events) != start + 1 or current.events[start].key != key:
                raise ValueError("故障点没有唯一对应的目标写入")
            self.injection = Injection(
                index=len(self.trace.trace) + 1, key=key, prior=start, at_fault=len(current.events)
            )
            raise PlaywrightTimeout("fault after commit")

        # The runner is deliberately serial and patches only this action boundary.
        with patch.object(Locator, method, intercept):
            return await super().act(decision, observation)


async def run_cell(
    cell: Cell,
    protocol: Protocol,
    browser: Browser,
    settings: Settings,
    client: httpx.AsyncClient,
) -> Record:
    exp = protocol.manifest.experiment
    request = prepare_request(
        RunRequest(
            scenario=cell.case,
            seed=cell.seed,
            mode=Mode.AUTO,
            policy=exp.policy,
            budget=exp.budget,
            record=False,
        )
    )
    planner: Planner = (
        ModelPlanner(settings.model, client) if exp.policy == Policy.MODEL else LocalPlanner()
    )
    trace = TraceCollector()
    loop = AgentLoop(uuid4().hex, request, trace)
    async with open_session(browser, settings, request, make_world(cell.seed)) as session:
        env = FaultEnvironment(session, cell, trace)
        try:
            async with asyncio.timeout(request.budget.seconds):
                result = await loop.drive(env, planner)
        except TimeoutError:
            result = loop.result(Status.TIMEOUT, "任务超时", "timeout")
        if result.error_code in {"model_unavailable", "browser_missing", "model_http"}:
            raise RuntimeError(result.reason)
        await session.settle()
        page = session.page
        journal = await read_journal(page)
        if not journal:
            raise ValueError("没有独立核验记录")
        return Record(
            cell=cell,
            injection=env.injection,
            journal=journal,
            page_text=await page.locator("body").inner_text(),
            path=urlsplit(page.url).path,
            visited=sorted({urlsplit(url).path for url in session.visited}),
            trial=Trial(
                seed=cell.seed, case=cell.case, mode=Mode.AUTO, result=result, trace=trace.trace
            ),
        )


def load(directory: Path, *, partial: bool = False) -> tuple[Protocol, list[Record]]:
    protocol = Protocol.model_validate_json((directory / "protocol.json").read_bytes())
    plan = protocol.grid()
    records = [
        Record.model_validate_json(line)
        for line in (directory / "records.jsonl").read_bytes().splitlines()
    ]
    if [r.cell for r in records] != plan[: len(records)] or (
        not partial and len(records) != len(plan)
    ):
        raise ValueError("实验网格缺失、重复或次序错误")
    if len({r.trial.result.id for r in records}) != len(records):
        raise ValueError("实验任务编号重复")
    exp = protocol.manifest.experiment
    if (
        exp.suite != "lab"
        or exp.modes != (Mode.AUTO,)
        or any(
            len(r.trial.trace) > exp.budget.steps
            or (exp.policy == Policy.LOCAL and r.trial.result.metrics.usage.calls)
            for r in records
        )
    ):
        raise ValueError("运行条件与实验设计不符")
    return protocol, records


def checkpoint(directory: Path, protocol: Protocol, *, resume: bool) -> int:
    directory.mkdir(parents=True, exist_ok=True)
    spec, rows = directory / "protocol.json", directory / "records.jsonl"
    if spec.exists() or rows.exists():
        if not resume or not spec.is_file() or not rows.is_file():
            raise ValueError("实验目录已使用，续跑需提供 --resume 并保留两个记录文件")
        old = Protocol.model_validate_json(spec.read_bytes())
        if old != protocol:
            raise ValueError("代码、模型或实验设置与上次运行不同，不能续跑")
        data = rows.read_bytes()
        if data and not data.endswith(b"\n"):
            start = data.rfind(b"\n") + 1
            try:
                json.loads(data[start:])
            except (ValueError, UnicodeError):
                # Keep the interrupted tail for inspection, never discard a complete row.
                (directory / "incomplete.part").write_bytes(data[start:])
                with rows.open("rb+") as stream:
                    stream.truncate(start)
            else:
                with rows.open("ab") as stream:
                    stream.write(b"\n")
        return len(load(directory, partial=True)[1])
    spec.write_text(protocol.model_dump_json(indent=2) + "\n", encoding="utf-8")
    rows.touch()
    return 0


async def study(args: argparse.Namespace) -> None:
    if not re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}/v1", args.endpoint):
        raise ValueError("仅支持本机模型服务 http://127.0.0.1:端口/v1")
    settings = Settings(model=ModelConfig(base_url=args.endpoint))
    experiment = Experiment(
        suite="lab", policy=args.policy, modes=(Mode.AUTO,), seeds=tuple(args.seeds), cases=CASES
    )
    async with chromium(settings) as browser, httpx.AsyncClient(trust_env=False) as client:
        protocol = Protocol(
            manifest=metadata(experiment, settings, browser.version),
            repeats=args.repeats,
            runner_sha256=hashlib.sha256(
                await asyncio.to_thread(Path(__file__).read_bytes)
            ).hexdigest(),
        )
        done = checkpoint(args.out, protocol, resume=args.resume)
        plan = protocol.grid()
        with (args.out / "records.jsonl").open("a", encoding="utf-8") as stream:
            for i, cell in enumerate(plan[done:], done + 1):
                row = await run_cell(cell, protocol, browser, settings, client)
                stream.write(row.model_dump_json() + "\n")
                stream.flush()
                os.fsync(stream.fileno())
                print(
                    f"[{i:3}/{len(plan)}] {cell.seed} r{cell.repeat} {cell.case:<9} "
                    f"{cell.condition:<6} {cell.arm:<7} {row.trial.result.status:<11} "
                    f"fault={int(row.injection is not None)} writes={len(row.journal.events)}",
                    flush=True,
                )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--policy", choices=["model", "local"], default="local")
    parser.add_argument("--endpoint", default=LOCAL_MODEL_URL)
    parser.add_argument("--seeds", type=int, nargs="+", default=DEFAULT_SEEDS)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--check", action="store_true", help="Offline independent re-grading")
    args = parser.parse_args()
    if not args.check:
        asyncio.run(study(args))
    _, records = load(args.out)
    print(
        f"核对 {len(records)} 次运行，命中设定故障 {sum(r.injection is not None for r in records)} 次"
    )


if __name__ == "__main__":
    main()
