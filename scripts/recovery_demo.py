"""Reproducible fault-injection demo for the offline lab, separate from benchmark scores."""

from __future__ import annotations

import argparse
import asyncio
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import Page

from webpilot.agent.context import Turn
from webpilot.agent.local import LocalPlanner
from webpilot.agent.loop import AgentLoop
from webpilot.browser.session import chromium, open_session
from webpilot.config import Settings
from webpilot.lab.world import make_world
from webpilot.models import (
    Action,
    Budget,
    Decision,
    Observation,
    Outcome,
    RunRequest,
    RunResult,
    Status,
)
from webpilot.runtime import PlaywrightEnv
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import export

GOAL = "查询订单 QY-1042 的物流，回答状态、预计送达日期和取件码。"
EXPECTED = ["action_timeout", "ok", "ok", "loop", "ok", "verification_failed", "ok", "verified"]


@asynccontextmanager
async def obstruct(page: Page) -> AsyncIterator[None]:
    """Wait for a real action timeout, without fabricating a browser error."""
    await page.evaluate("""() => {
        const blocker = document.createElement('div');
        blocker.id = 'temporary-overlay';
        blocker.style.cssText = 'position:fixed;inset:0;z-index:2147483646';
        document.body.appendChild(blocker);
    }""")
    try:
        yield
    finally:
        await page.evaluate("() => document.getElementById('temporary-overlay')?.remove()")


async def replace_link(page: Page, *, duplicate: bool = False) -> None:
    """Change the link's identity and index. Optionally leave two identical candidates."""
    await page.locator('a[href="/orders"]').evaluate(
        """(el, duplicate) => {
        const copy = el.cloneNode(true);
        copy.removeAttribute('data-webpilot-id');
        if (duplicate) {
            el.replaceWith(copy, copy.cloneNode(true));
            return;
        }
        const extra = document.createElement('button');
        extra.textContent = '新增入口';
        el.before(extra);
        el.replaceWith(copy);
    }""",
        duplicate,
    )


class UnreliablePage(PlaywrightEnv):
    """Mutate the test page strictly between observation and execution."""

    attempts = 0

    async def act(self, decision: Decision, observation: Observation) -> Outcome:
        self.attempts += 1
        page = self.session.page
        if self.attempts == 1:
            async with obstruct(page):
                return await super().act(decision, observation)
        if self.attempts == 2:
            await replace_link(page)
        return await super().act(decision, observation)


class RepeatingPlanner(LocalPlanner):
    """Inject two no-progress proposals and one unearned completion claim."""

    async def decide(self, turn: Turn) -> Decision:
        step = turn.memory.step + 1
        if step in {3, 4}:
            box = next(control for control in turn.obs.elements if control.role == "textbox")
            return Decision(
                intent="演练 · 聚焦输入框" if step == 3 else "演练 · 重复点击同一输入框",
                action=Action(tool="click", target=box.id),
            )
        if step == 6:
            return Decision(
                intent="演练 · 在取得回执前就作答",
                action=Action(tool="finish", value="尚未查到物流信息。"),
            )
        decision = await super().decide(turn)
        if step in {1, 2}:
            decision.intent = (
                "故障注入演练 · 注入临时遮挡" if step == 1 else "演练 · 替换原链接"
            ) + "后查询"
        return decision


def save(journal: Journal, uid: str, target: Path) -> None:
    data = export(journal, uid, "html")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as file:
        file.write(data)


async def exercise(target: Path) -> RunResult:
    if await asyncio.to_thread(target.exists):
        raise FileExistsError(f"请指定新的输出文件，已有 {target}")
    request = RunRequest(goal=GOAL, seed=42, budget=Budget(steps=12, seconds=60, action_ms=900))
    with tempfile.TemporaryDirectory(prefix="webpilot-exercise-") as directory:
        settings = Settings(data_dir=Path(directory))
        journal = Journal(settings.data_dir)
        uid = journal.create(request).id
        journal.transition(uid, Status.RUNNING)
        async with (
            chromium(settings) as browser,
            open_session(browser, settings, request, make_world(request.seed)) as session,
        ):
            loop = AgentLoop(uid, request, Recorder(journal, uid))
            async with asyncio.timeout(request.budget.seconds):
                result = await loop.drive(UnreliablePage(session), RepeatingPlanner())
        journal.finish(result)
        steps = journal.steps(uid)
        codes = [step.outcome.code for step in steps]
        for step in steps:
            print(step.index, step.outcome.code, step.outcome.detail)
        if (
            result.status != Status.SUCCEEDED
            or not result.check
            or not result.check.independent
            or not result.check.passed
            or result.metrics.relocations != 1
            or result.metrics.replans != 3
            or result.metrics.loops != 1
            or codes != EXPECTED
        ):
            raise RuntimeError(f"故障演练未通过，实际轨迹为 {codes}")
        await asyncio.to_thread(save, journal, uid, target)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="新建的离线 HTML 文件")
    args = parser.parse_args()
    outcome = asyncio.run(exercise(args.out))
    print(outcome.answer)
    print("故障演练已通过", args.out.resolve())
