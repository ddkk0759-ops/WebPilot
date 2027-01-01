"""Local, isolated single-field lookups, optionally injecting one rejected first proposal."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
import reproduce
from directory_study import MODEL, Entry, digest, protocol, save
from lookup_site import DETAIL, Question, environment, schedule
from playwright.async_api import Browser

from webpilot.agent.context import Turn
from webpilot.agent.loop import AgentLoop
from webpilot.agent.model import ModelPlanner, parse_move
from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Decision, Schema, Status, Tool
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import export
from webpilot.web.trace import read_trace

BAD_MOVE = '{"intent":"读取字段","tool":"read","target":null,"value":""}'


class OneError(ModelPlanner):
    """Only the first proposal is synthetic. No request or token for that turn."""

    async def decide(self, turn: Turn) -> Decision:
        if not turn.memory.step:
            return parse_move(BAD_MOVE, turn.obs)
        return await super().decide(turn)


def plan(source: str, browser: str, injected: bool) -> dict[str, Any]:
    result = protocol(source, browser)
    for name in ("lookup_study.py", "lookup_site.py"):
        result["runner"][name] = digest(Path(__file__).with_name(name).read_bytes())
    result["schedule"] = [q.key for q in schedule()]
    result["first_proposal"] = BAD_MOVE if injected else "model"
    return result


class Score(Schema):
    key: str
    uid: str
    screen: str
    page: str
    passed: bool
    direct: bool
    invalid: int
    retries: int
    answer: str
    images: int
    calls: int
    tokens: int
    hinted: int


def assess(folder: Path, q: Question, entry: Entry, injected: bool) -> Score:
    path = folder / (q.key + ".zip")
    if entry.key != q.key or digest(path.read_bytes()) != entry.sha256:
        raise ValueError("任务顺序或轨迹摘要不一致")
    view, steps = read_trace(path)
    result, profile, usage = view.result, view.profile, view.metrics.usage
    if (
        not result
        or len(steps) <= int(injected)
        or not profile
        or not profile.local
        or profile.model != MODEL
        or profile.response_format != "json_object"
        or view.request != q.request()
        or not usage.calls
        or any(not s.context for s in steps)
        or sum(s.usage.calls for s in steps) != usage.calls
        or sum(s.usage.tokens for s in steps) != usage.tokens
    ):
        raise ValueError("配置、轨迹或调用用量不符")
    first = steps[0]
    obs = first.observation
    if (
        not obs.preview
        or obs.url != DETAIL
        or not obs.fingerprint
        or obs.truncated
        or not entry.opened
        or any(url != DETAIL for url in entry.opened)
        or any(s not in obs.text or s not in obs.ax for s in (q.card.name, q.label, q.expected))
        or first.usage.calls != int(not injected)
        or (
            injected
            and (
                first.usage.tokens
                or first.decision
                or first.outcome.code != "invalid_decision"
                or not first.replan
                or steps[1].observation.fingerprint != obs.fingerprint
            )
        )
    ):
        raise ValueError("首屏或首个提议与计划不符")
    last = steps[-1]
    passed = view.status == Status.SUCCEEDED
    if passed and (
        not result.check
        or not result.check.independent
        or not result.check.passed
        or result.answer.strip() != q.expected
        or result.check.evidence != [q.card.name, q.label, q.expected]
        or not last.decision
        or last.decision.action.tool != Tool.FINISH
        or last.decision.action.value != result.answer
        or last.observation.url != DETAIL
    ):
        raise ValueError("成功任务缺少字段、可见值或独立核对证据")
    return Score(
        key=q.key,
        uid=result.id,
        screen=digest(obs.preview),
        page=obs.fingerprint,
        passed=passed,
        direct=passed and len(steps) == 1 + int(injected),
        invalid=sum(s.outcome.code == "invalid_decision" for s in steps[int(injected) :]),
        retries=sum(s.replan for s in steps[int(injected) :]),
        answer=result.answer,
        images=usage.images,
        calls=usage.calls,
        tokens=usage.tokens,
        hinted=sum(bool(s.context and '"value":"原文"' in s.context.text) for s in steps),
    )


def read(folder: Path, source: str, injected: bool, partial: bool = False) -> list[Score]:
    spec = json.loads((folder / "protocol.json").read_bytes())
    if not spec["browser"] or spec != plan(source, spec["browser"], injected):
        raise ValueError("版本、网页、任务顺序或采集脚本发生变化")
    raw = (folder / "runs.jsonl").read_bytes()
    entries = [Entry.model_validate_json(line) for line in raw.splitlines()]
    cases = schedule()
    if (
        (raw and not raw.endswith(b"\n"))
        or len(entries) > len(cases)
        or (not partial and len(entries) != len(cases))
    ):
        raise ValueError("记录条数或结尾不一致")
    rows = [
        assess(folder, q, e, injected) for q, e in zip(cases[: len(entries)], entries, strict=True)
    ]
    seen: dict[int, tuple[str, str]] = {}
    for q, r in zip(cases[: len(rows)], rows, strict=True):
        if seen.setdefault(q.index, (r.page, r.screen)) != (r.page, r.screen):
            raise ValueError("同一条目的页面或截图不一致")
    if len({r.uid for r in rows}) != len(rows):
        raise ValueError("同一次运行被重复使用")
    return rows


async def collect(
    folder: Path,
    q: Question,
    browser: Browser,
    model: ModelConfig,
    client: httpx.AsyncClient,
    injected: bool,
) -> Entry:
    req = q.request()
    with TemporaryDirectory() as temp:
        ledger = Journal(Path(temp))
        run = ledger.create(req, model=model)
        ledger.transition(run.id, Status.RUNNING)
        agent = AgentLoop(run.id, req, Recorder(ledger, run.id))
        planner = (OneError if injected else ModelPlanner)(model, client)
        async with environment(browser, q) as env:
            async with asyncio.timeout(req.budget.seconds):
                result = await agent.drive(env, planner)
            if result.error_code in {"model_unavailable", "model_http", "browser_missing"}:
                raise RuntimeError(result.reason)
            opened = env.site.opened.copy()
        ledger.finish(result)
        payload = export(ledger, run.id, "zip")
        entry = Entry(key=q.key, sha256=digest(payload), opened=opened)
        with (folder / (q.key + ".zip")).open("xb") as stream:
            stream.write(payload)
        return entry


async def capture(folder: Path, source: str, injected: bool, port: int, resume: bool) -> None:
    if fingerprint_code() != source or not 1 <= port <= 65535:
        raise ValueError("源码或端口不一致")
    model = ModelConfig(base_url=f"http://127.0.0.1:{port}/v1", model=MODEL)
    async with (
        chromium(Settings(model=model)) as browser,
        httpx.AsyncClient(trust_env=False) as client,
    ):
        log = folder / "runs.jsonl"
        spec = folder / "protocol.json"
        if not resume:
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
            save(spec, plan(source, browser.version, injected))
            await asyncio.to_thread(log.touch, exist_ok=False)
        if json.loads(spec.read_bytes()) != plan(source, browser.version, injected):
            raise ValueError("环境或配置变化")
        start = len(read(folder, source, injected, True))
        with log.open("a", encoding="utf-8") as stream:
            for i, q in enumerate(schedule()[start:], start + 1):
                entry = await collect(folder, q, browser, model, client, injected)
                r = assess(folder, q, entry, injected)
                stream.write(entry.model_dump_json() + "\n")
                stream.flush()
                os.fsync(stream.fileno())
                print(i, q.key, r.passed, r.direct, r.calls, r.images, r.tokens, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--source", required=True)
    parser.add_argument("--inject", action="store_true")
    parser.add_argument("--port", type=int, default=8181)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.resume and not args.run:
        parser.error("仅用于继续采集")
    if args.run and args.source != fingerprint_code():
        with reproduce.prepared_source(args.source) as src:
            subprocess.run(
                [sys.executable, __file__, *sys.argv[1:]],
                check=True,
                env=reproduce.verify_source(args.source, src),
            )
        return
    if args.run:
        asyncio.run(capture(args.run, args.source, args.inject, args.port, args.resume))
    rows = read(args.run or args.check, args.source, args.inject)
    print(
        {
            key: sum(getattr(r, key) for r in rows)
            for key in (
                "passed",
                "direct",
                "invalid",
                "retries",
                "images",
                "calls",
                "tokens",
                "hinted",
            )
        }
    )


if __name__ == "__main__":
    main()
