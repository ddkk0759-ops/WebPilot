"""Exercise the agent loop after a local test form changes during an action proposal."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx
from form_changes import TABLE, environment, examples, prepare, sources

from webpilot.agent.loop import AgentLoop
from webpilot.agent.model import ModelPlanner
from webpilot.agent.planner import Planner
from webpilot.config import ModelConfig
from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.gym_worker import Episode
from webpilot.eval.miniwob import MiniwobPlanner
from webpilot.eval.report import TraceCollector
from webpilot.models import (
    Budget,
    Check,
    Decision,
    Observation,
    Outcome,
    Policy,
    RunRequest,
    Tool,
)

CHANGES = tuple(c.change for c in examples(TABLE) if c.route == "click")
# The page intentionally cannot support a verified submission in these cases.
INCOMPLETE = {"label", "duplicate", "hidden", "loading", "renamed"}
LIMIT = Budget(steps=6, seconds=180, replans=3)


def expected(change: str) -> list[str] | None:
    if change in INCOMPLETE:
        return None
    return ["R5", "P9" if change == "source" else "P8"] + (["E3"] if change == "extra" else [])


class LocalForm:
    """Use one sync BrowserGym thread. Only the evaluator can see page events."""

    def __init__(self, pool: ThreadPoolExecutor, worker: Episode, change: str) -> None:
        self.pool = pool
        self.worker = worker
        self.change = change
        self.at: int | None = None
        self.index = 0
        self.check: Check | None = None
        self.events: list[list[str]] = []
        self.snapshots: list[dict[str, Any]] = []

    async def observe(self, goal: str, *, force_vision: bool = False) -> Observation:
        self.index += 1
        obs, frame = await asyncio.wrap_future(
            self.pool.submit(self.worker.observe, force=force_vision)
        )
        result = Observation.model_validate_json(obs.model_dump_json())
        if frame:
            result.image = base64.b64decode(frame, validate=True)
        return result

    def dispatch(self, decision: Decision) -> Outcome:
        page = self.worker.page
        if self.at is None:
            self.at = self.index
            self.snapshots.append(page.evaluate("window.snapshot()"))
            page.evaluate("name => window.change(name)", self.change)
            self.snapshots.append(page.evaluate("window.snapshot()"))
        reply = self.worker.act(decision.action.model_dump(mode="json"))
        self.events = page.evaluate("window.events")
        submits = [values for kind, *values in self.events if kind == "submit"]
        if submits:
            passed = len(submits) == 1 and submits[0] == expected(self.change)
            self.check = Check(
                passed=passed,
                detail="新表单核对通过" if passed else "提交内容不符合当前表单",
                evidence=["local-form", f"submissions={len(submits)}"],
            )
        return Outcome(
            ok=reply["ok"],
            changed=reply["changed"],
            code="ok" if reply["ok"] else reply.get("code", "gym_action"),
            detail=reply["error"] or "本地浏览器已执行动作",
        )

    async def act(self, decision: Decision, observation: Observation) -> Outcome:
        if decision.action.tool == Tool.INSPECT:
            return Outcome(ok=True, detail="下次观察将补充截图")
        return await asyncio.wrap_future(self.pool.submit(self.dispatch, decision))

    def terminal(self) -> Check | None:
        return self.check

    async def verify(self, observation: Observation, answer: str) -> Check:
        return self.check or Check(passed=False, detail="未提交")


async def collect(path: Path, port: int | None) -> None:
    config = (
        ModelConfig(base_url=f"http://127.0.0.1:{port}/v1", timeout_s=90, context_window=5120)
        if port is not None
        else None
    )
    actor = Policy.MODEL if config else Policy.LOCAL
    manifest = {
        "experiment": "local-form-followup",
        "engine": version("browsergym-core"),
        "playwright": version("playwright"),
        "code": fingerprint_code(),
        "sources": {
            **sources(),
            Path(__file__).name: hashlib.sha256(
                await asyncio.to_thread(Path(__file__).read_bytes)
            ).hexdigest(),
        },
        "goal": TABLE,
        "changes": CHANGES,
        "policy": actor.value,
        "model": config.model_dump(exclude={"base_url", "api_key"}) if config else None,
        "budget": LIMIT.model_dump(),
    }
    async with httpx.AsyncClient(trust_env=False) as client:
        if config:
            info = await client.get(config.base_url + "/models", timeout=45)
            info.raise_for_status()
            if config.model not in {m["id"] for m in info.json()["data"]}:
                raise ValueError("本机服务缺少指定模型")
        with path.open("x", encoding="utf-8") as output, ThreadPoolExecutor(max_workers=1) as pool:
            import browsergym.core

            session = environment(TABLE)
            try:
                env = await asyncio.wrap_future(pool.submit(session.__enter__))
                browser = await asyncio.wrap_future(pool.submit(lambda: env.browser.version))
                output.write(json.dumps({**manifest, "chromium": browser}) + "\n")
                for change in CHANGES:
                    worker = await asyncio.wrap_future(pool.submit(prepare, env, "click"))
                    task = LocalForm(pool, worker, change)
                    trace = TraceCollector(record_usage=True)
                    request = RunRequest(goal=TABLE, policy=actor, record=False, budget=LIMIT)
                    agent = AgentLoop("form-" + change, request, trace, engine="browsergym")
                    planner: Planner = ModelPlanner(config, client) if config else MiniwobPlanner()
                    try:
                        async with asyncio.timeout(LIMIT.seconds):
                            result = await agent.drive(task, planner)
                    except TimeoutError:
                        result = agent.timeout_result()
                    record = {
                        "change": change,
                        "changed_at": task.at,
                        "snapshots": task.snapshots,
                        "events": task.events,
                        "result": result.model_dump(mode="json"),
                        "trace": [t.model_dump(mode="json") for t in trace.trace],
                    }
                    output.write(
                        json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
                    )
                    output.flush()
                    print(
                        change,
                        result.status,
                        [t.outcome for t in trace.trace],
                        task.events,
                        flush=True,
                    )
            finally:
                try:
                    await asyncio.wrap_future(pool.submit(session.__exit__, None, None, None))
                finally:
                    await asyncio.wrap_future(
                        pool.submit(lambda: browsergym.core._get_global_playwright().stop())
                    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--local-model-port", type=int, help="仅连接 127.0.0.1，省略时使用规则")
    options = cli.parse_args()
    if options.out.exists() or options.out.is_symlink():
        cli.error("请指定新的输出文件")
    if options.local_model_port is not None and not 1 <= options.local_model_port <= 65535:
        cli.error("端口不在有效范围")
    asyncio.run(collect(options.out, options.local_model_port))
