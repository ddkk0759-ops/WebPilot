"""Public async Python entry point."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, suppress
from uuid import uuid4

import httpx
from playwright.async_api import Browser, Error
from playwright.async_api import TimeoutError as PlaywrightTimeout

from webpilot.agent.context import Turn
from webpilot.agent.limits import stop_candidate
from webpilot.agent.local import LocalPlanner
from webpilot.agent.loop import AgentLoop, Events, ms
from webpilot.agent.model import ModelPlanner
from webpilot.agent.planner import Planner
from webpilot.browser.network import Blocked
from webpilot.browser.perception import PageChanged
from webpilot.browser.session import BrowserSession, chromium, open_session
from webpilot.config import Settings
from webpilot.lab.intent import prepare_request
from webpilot.lab.verify import audit_incomplete, verify
from webpilot.lab.world import make_world
from webpilot.models import (
    Check,
    Decision,
    Observation,
    Outcome,
    Policy,
    RunRequest,
    RunResult,
    Status,
    WriteOperation,
)


class PlaywrightEnv:
    def __init__(self, session: BrowserSession) -> None:
        self.session = session

    async def observe(self, goal: str, *, force_vision: bool = False) -> Observation:
        return await self.session.observe(goal, force_vision=force_vision)

    async def evidence_stop(self, turn: Turn) -> Decision | None:
        candidate = stop_candidate(turn.goal, turn.obs, turn.memory.facts)
        if not candidate:
            return None
        fresh = await self.session.reread_for_stop(turn.obs)
        if fresh and candidate == stop_candidate(turn.goal, fresh, turn.memory.facts):
            return candidate
        return None

    async def reread_for_answer(
        self, old: Observation, confirmed: frozenset[WriteOperation]
    ) -> Observation | None:
        return await self.session.reread_for_answer(old, confirmed)

    async def act(self, decision: Decision, observation: Observation) -> Outcome:
        if decision.reused:
            return await self.session.execute(decision.action, observation, reused=True)
        return await self.session.execute(decision.action, observation)

    async def verify(self, observation: Observation, answer: str) -> Check:
        try:
            return await verify(self.session, self.session.request, observation, answer)
        except PlaywrightTimeout:
            return Check(passed=False, detail="读取回执超时，重新观察并核验，避免重复提交")
        except (Error, PageChanged):
            return Check(passed=False, detail="核验期间页面发生变化，请重新观察回执")

    def terminal(self) -> Check | None:
        return None

    def interrupted_write(self) -> Outcome | None:
        return self.session.interrupted_write


async def run(
    request: RunRequest,
    *,
    settings: Settings | None = None,
    events: Events | None = None,
    browser: Browser | None = None,
    run_id: str | None = None,
    planner: Planner | None = None,
) -> RunResult:
    """Run one isolated task. Caller-owned browsers are never closed here."""
    request = prepare_request(request)
    settings = settings or Settings.load()
    loop = AgentLoop(run_id or uuid4().hex, request, events)
    try:
        async with asyncio.timeout(request.budget.seconds), AsyncExitStack() as stack:
            if planner is None:
                if request.policy == Policy.MODEL:
                    client = await stack.enter_async_context(httpx.AsyncClient(trust_env=False))
                    planner = ModelPlanner(settings.model, client)
                else:
                    planner = LocalPlanner()
            if browser is None:
                browser = await stack.enter_async_context(chromium(settings))
            world = None if request.start_url else make_world(request.seed)
            session = await stack.enter_async_context(
                open_session(browser, settings, request, world)
            )
            if world:
                session.wait_before_write = getattr(loop.events, "wait_before_write", None)
                session.confirm_write = getattr(loop.events, "confirm_write", None)
                session.before_write = getattr(loop.events, "before_write", None)
            result = await loop.drive(PlaywrightEnv(session), planner)
            loop.finishing()
            if world and result.status != Status.SUCCEEDED and not result.check:
                # The loop is over. A diagnostic read must never alter its verdict
                # or lead to another action when the original result is uncertain.
                remaining = request.budget.seconds - ms(loop.started) / 1000
                if remaining > 0.3:
                    with suppress(Error, PageChanged, TimeoutError):
                        async with asyncio.timeout(min(1, remaining - 0.2)):
                            result.check = await audit_incomplete(
                                session, stopped=result.error_code == "stopped"
                            )
                    result.metrics.elapsed_ms = ms(loop.started)
            return result
    except Blocked as exc:
        return loop.result(Status.FAILED, str(exc), "blocked")
    except PageChanged as exc:
        return loop.result(Status.FAILED, str(exc), "page_changed")
    except (PlaywrightTimeout, TimeoutError):
        return loop.timeout_result()
    except Error as exc:
        if "Executable doesn't exist" in str(exc):
            return loop.result(Status.FAILED, "请先安装 Playwright Chromium", "browser_missing")
        return loop.result(Status.FAILED, "浏览器操作失败，请检查页面是否可访问", "browser_error")
