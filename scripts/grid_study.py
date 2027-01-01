"""Offline grid fixtures, real Chromium verification and optional local inference."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from grid_cases import ORIGIN, PAGE, Question, Split, Start, digest, manifest, questions, schedule
from grid_results import FIXTURES, Move, Trial, protocol, read, summarize
from playwright.async_api import Browser, Route

from webpilot.agent.context import Turn
from webpilot.agent.loop import AgentLoop, Events
from webpilot.agent.model import ModelPlanner
from webpilot.browser.network import Network
from webpilot.browser.session import BrowserSession, chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.lab.verify import verify
from webpilot.models import Action, Decision, Metrics, Step, Tool
from webpilot.runtime import PlaywrightEnv


@asynccontextmanager
async def page_for(browser: Browser, q: Question, start: Start) -> AsyncIterator[BrowserSession]:
    html = q.render()

    async def serve(route: Route) -> None:
        if route.request.method != "GET" or route.request.url != PAGE:
            await route.abort()
            return
        await route.fulfill(body=html, content_type="text/html; charset=utf-8")

    async with await browser.new_context(
        viewport={"width": 1100, "height": 720}, offline=True, service_workers="block"
    ) as context:
        await context.route("**/*", serve)
        session = BrowserSession(context, Network(None, (ORIGIN,)), q.request(start))
        await session.start(PAGE)
        yield session


async def preflight(browser: Browser, split: Split) -> None:
    """Check the fixtures, not the planner. Reject questions the verifier cannot grade."""
    if manifest(split) != FIXTURES[split]:
        raise ValueError("题目、顺序或预算发生变化")
    for q in questions(split):
        async with page_for(browser, q, "live") as session:
            obs = await session.observe(q.goal)
            if obs.url != PAGE or not all(value in obs.text for value in (q.answer, q.neighbor)):
                raise ValueError(f"{q.name} 缺少可见单元格")
            good = await verify(session, session.request, obs, q.answer)
            bad = await verify(session, session.request, obs, q.neighbor)
            if not (good.passed and good.independent and good.field_evidence):
                raise ValueError(f"{q.name} 不能独立确认正确行，{good.detail}")
            if bad.passed or not bad.independent or q.answer in bad.detail:
                raise ValueError(f"{q.name} 没有安全地拒绝另一行")
    print(f"{split} 通过 {len(questions(split))} 对正反检查，未调用模型", flush=True)


async def check_all() -> None:
    async with chromium(Settings()) as browser:
        await preflight(browser, "development")
        await preflight(browser, "holdout")


class WrongRow(ModelPlanner):
    """Replace one proposal, keeping the model unaware of the task evaluator."""

    def __init__(self, config: ModelConfig, client: httpx.AsyncClient, alternate: str):
        super().__init__(config, client)
        self.alternate = alternate

    async def decide(self, turn: Turn) -> Decision:
        if not turn.memory.step:
            return Decision(
                intent="回答表格查询", action=Action(tool=Tool.FINISH, value=self.alternate)
            )
        return await super().decide(turn)


class Recorder(Events):
    def __init__(self) -> None:
        self.moves: list[Move] = []

    async def completed(self, step: Step, metrics: Metrics) -> None:
        self.moves.append(Move.from_step(step))


async def measure(
    browser: Browser, q: Question, start: Start, config: ModelConfig, client: httpx.AsyncClient
) -> Trial:
    planner = (
        WrongRow(config, client, q.neighbor)
        if start == "neighbor"
        else ModelPlanner(config, client)
    )
    recorder = Recorder()
    async with page_for(browser, q, start) as session:
        agent = AgentLoop(q.name, session.request, recorder)
        try:
            async with asyncio.timeout(session.request.budget.seconds):
                result = await agent.drive(PlaywrightEnv(session), planner)
        except TimeoutError:
            result = agent.timeout_result()
    trial = Trial(
        id=q.name,
        start=start,
        html=digest(q.render()),
        status=result.status,
        answer=result.answer,
        error=result.error_code,
        elapsed_ms=result.metrics.elapsed_ms,
        usage=result.metrics.usage,
        moves=recorder.moves,
    )
    trial.inspect(q, start)
    return trial


def check_destination(path: Path, port: int, resume: bool) -> None:
    if not 1 <= port <= 65535 or path.is_symlink() or path.exists() != resume:
        raise ValueError("请检查本地端口、输出路径或续跑选项")
    if resume and not path.is_file():
        raise ValueError("续跑需要指定已有的记录文件")


async def collect(path: Path, split: Split, port: int, resume: bool) -> None:
    check_destination(path, port, resume)
    async with chromium(Settings()) as browser, httpx.AsyncClient(trust_env=False) as client:
        spec = protocol(split, browser.version, fingerprint_code())
        offset = 0
        if resume:
            saved, rows = read(path, partial=True)
            if saved != spec:
                raise ValueError("不能混用版本、浏览器或题组")
            offset = len(rows)
        config = ModelConfig(
            base_url=f"http://127.0.0.1:{port}/v1",
            model=spec.model,
            timeout_s=spec.timeout_s,
            context_window=spec.context,
            response_format=spec.response_format,
        )
        order = schedule(split)
        if offset == len(order):
            return
        models = await client.get(config.base_url + "/models", timeout=45)
        models.raise_for_status()
        if config.model not in [item.get("id") for item in models.json()["data"]]:
            raise ValueError("本地服务未提供指定模型")
        with path.open("a" if resume else "x", encoding="utf-8") as output:
            if not resume:
                print(spec.model_dump_json(), file=output, flush=True)
            for index, (q, start) in enumerate(order[offset:], start=offset + 1):
                trial = await measure(browser, q, start, config, client)
                print(trial.model_dump_json(), file=output, flush=True)
                print(
                    index,
                    q.name,
                    start,
                    trial.status,
                    trial.usage.calls,
                    trial.usage.tokens,
                    flush=True,
                )
                if any(m.outcome in {"model_http", "model_unavailable"} for m in trial.moves):
                    raise ValueError("模型服务异常，已保留本题，检查服务后再续跑")


def main() -> None:
    parser = argparse.ArgumentParser(description="读表实验。仅 --out 或 --resume 调用本机模型")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--preflight", action="store_true", help="用断网 Chromium 检查所有题目")
    action.add_argument("--check", type=Path, help="离线核对一组记录并重新计分")
    action.add_argument("--out", type=Path, help="新建一组模型记录")
    action.add_argument("--resume", type=Path, help="核对已记录的前缀，从下一道题继续")
    parser.add_argument("--split", choices=list(FIXTURES))
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if args.check or args.preflight:
        if args.split or args.port is not None:
            parser.error("离线核对无需指定题组或端口")
    elif not args.split:
        parser.error("调用本机模型时请指定 --split")
    if args.preflight:
        asyncio.run(check_all())
        return
    path = args.check or args.out or args.resume
    if not args.check:
        asyncio.run(
            collect(
                path, args.split, args.port if args.port is not None else 8181, bool(args.resume)
            )
        )
    header, rows = read(path)
    print(header.split, header.source)
    print(json.dumps(summarize(header.split, rows), indent=2))


if __name__ == "__main__":
    main()
