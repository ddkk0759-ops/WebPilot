"""Async adapter for official BrowserGym MiniWoB++ episodes."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import os
import sys
from collections.abc import Callable
from contextlib import AsyncExitStack, suppress
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import httpx

from webpilot.agent.loop import AgentLoop, Events
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import ModelPlanner
from webpilot.agent.planner import Planner
from webpilot.config import Settings
from webpilot.eval.miniwob import BENCH_TASKS, CORE_TASKS, MiniwobPlanner
from webpilot.models import (
    Budget,
    Check,
    Decision,
    Mode,
    Observation,
    Outcome,
    Policy,
    RunRequest,
    RunResult,
    Status,
    Tool,
)


def miniwob_path() -> Path:
    url = os.environ.get("MINIWOB_URL", "")
    if not url:
        return Path(".local/miniwob/miniwob/html/miniwob").resolve()
    parsed = urlsplit(url)
    if parsed.scheme != "file" or parsed.netloc or not parsed.path.startswith("/"):
        raise ValueError("MINIWOB_URL 只接受本机 file:/// 任务目录")
    return Path(unquote(parsed.path)).resolve()


def check_gym(cases: tuple[str, ...] = CORE_TASKS) -> Path:
    try:
        available = importlib.util.find_spec("browsergym.miniwob") is not None
    except ModuleNotFoundError:
        available = False
    if not available:
        raise ValueError("缺少 BrowserGym，请先运行 uv sync --extra gym")
    root = miniwob_path()
    if not cases or not set(cases).issubset(BENCH_TASKS):
        raise ValueError("不支持的 MiniWoB++ 任务列表")
    if not all((root / (task + ".html")).is_file() for task in cases):
        raise ValueError("未找到 MiniWoB++ 本地网页，请先运行 ./scripts/setup-miniwob.sh")
    return root


class WorkerFailure(RuntimeError):
    pass


class GymEnv:
    def __init__(self, task: str, seed: int, mode: Mode, record: bool) -> None:
        if task not in BENCH_TASKS:
            raise ValueError("不支持的 MiniWoB 任务")
        self.task = task
        self.seed = seed
        self.mode = mode
        self.record = record
        self.process: asyncio.subprocess.Process | None = None
        self._terminal: Check | None = None
        self._observed: Observation | None = None

    async def _exchange(self, command: dict[str, Any] | None = None) -> dict[str, Any]:
        process = self.process
        if not process or not process.stdin or not process.stdout:
            raise WorkerFailure("评测进程未启动")
        try:
            if command:
                process.stdin.write(json.dumps(command).encode() + b"\n")
                await process.stdin.drain()
            data = await process.stdout.readline()
            if not data:
                raise WorkerFailure("BrowserGym 提前退出，请确认浏览器与网页文件已安装")
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ValueError("invalid response")
            return result
        except (OSError, ValueError) as exc:
            raise WorkerFailure("BrowserGym 通信失败") from exc

    async def start(self) -> str:
        root = check_gym((self.task,))
        env = os.environ.copy()
        env.pop("WEBPILOT_API_KEY", None)
        env["MINIWOB_URL"] = root.as_uri() + "/"
        self.process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "webpilot.eval.gym_worker",
            self.task,
            str(self.seed),
            self.mode.value,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env=env,
            limit=2 * 1024 * 1024,
        )
        result = await self._exchange()
        return str(result["goal"])

    async def close(self) -> None:
        self._observed = None
        proc = self.process
        if proc is None or proc.returncode is not None:
            return
        if proc.stdin:
            proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except TimeoutError:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()

    async def observe(self, goal: str, *, force_vision: bool = False) -> Observation:
        self._observed = None
        response = await self._exchange(
            {"op": "observe", "force": force_vision, "record": self.record}
        )
        obs = Observation.model_validate(response["observation"])
        if response["frame"]:
            frame = base64.b64decode(response["frame"], validate=True)
            if self.record:
                obs.preview = frame
            if "vision" in obs.channels:
                obs.image = frame
        self._observed = obs
        return obs

    async def act(self, decision: Decision, observation: Observation) -> Outcome:
        if decision.action.tool == Tool.INSPECT:
            if self.mode != Mode.AUTO:
                return Outcome(ok=False, code="mode", detail="当前实验禁止切换感知方式")
            return Outcome(ok=True, detail="下次观察将补充截图")
        # Numeric targets belong to exactly one observation. A refreshed
        # worker may have reassigned the same number to a different control.
        if self._observed is not observation or self._terminal:
            return Outcome(ok=False, code="not_sent", detail="观察已过期，未发送操作，请重新观察")
        self._observed = None
        response = await self._exchange(
            {"op": "act", "action": decision.action.model_dump(mode="json")}
        )
        if response.get("code") == "not_sent":
            return Outcome(ok=False, code="not_sent", changed=True, detail=response["error"])
        if response["done"]:
            reward = float(response["reward"])
            self._terminal = Check(
                passed=reward > 0,
                detail=f"MiniWoB++ 环境已终止，奖励 {reward:g}",
                evidence=[
                    f"browsergym/miniwob.{self.task}",
                    f"seed={self.seed}",
                    f"reward={reward:g}",
                ],
            )
        return Outcome(
            ok=response["ok"],
            changed=response["changed"],
            code="ok" if response["ok"] else "gym_action",
            detail=response["error"] or "BrowserGym 已执行动作",
        )

    def terminal(self) -> Check | None:
        return self._terminal

    async def verify(self, observation: Observation, answer: str) -> Check:
        return self._terminal or Check(passed=False, detail="环境尚未发出终止奖励，请继续操作页面")


async def run_gym(
    task: str,
    *,
    seed: int = 42,
    mode: Mode = Mode.AUTO,
    policy: Policy = Policy.LOCAL,
    budget: Budget | None = None,
    settings: Settings | None = None,
    events: Events | None = None,
    record: bool = False,
    run_id: str | None = None,
    pace_ms: int = 0,
    on_goal: Callable[[str], None] | None = None,
) -> RunResult:
    """Run one episode. The optional callback observes the goal at reset, before planning."""
    settings = settings or Settings.load()
    request = RunRequest(
        goal="miniwob." + task,
        mode=mode,
        policy=policy,
        seed=seed,
        record=record,
        pace_ms=pace_ms,
        budget=budget or Budget(steps=12, seconds=150),
    )
    loop = AgentLoop(run_id or uuid4().hex, request, events, engine="browsergym")
    session = GymEnv(task, seed, mode, record)
    try:
        async with asyncio.timeout(request.budget.seconds), AsyncExitStack() as stack:
            request.goal = await session.start()
            # Reset supplies the actual instruction. The placeholder task name
            # used while timing startup must never become the memory's goal.
            loop.memory = TraceMemory(goal=request.goal)
            if on_goal:
                on_goal(request.goal)
            planner: Planner
            if policy == Policy.MODEL:
                client = await stack.enter_async_context(httpx.AsyncClient(trust_env=False))
                planner = ModelPlanner(settings.model, client)
            else:
                planner = MiniwobPlanner()
            result = await loop.drive(session, planner)
            loop.finishing()
            return result
    except TimeoutError:
        return loop.timeout_result()
    except WorkerFailure as exc:
        return loop.result(Status.FAILED, str(exc), "gym_worker")
    finally:
        await session.close()
