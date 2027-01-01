"""Run one fixed version on the transfer tasks or validate the original captures."""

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
from directory_site import HOME, ORIGIN
from directory_study import MODEL, Entry, digest, protocol, save
from hours_transfer import Question, environment, schedule
from playwright.async_api import Browser

from webpilot.agent.loop import AgentLoop
from webpilot.agent.model import ModelPlanner
from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Schema, Status, Tool
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import export
from webpilot.web.trace import read_trace


def plan(source: str, browser: str) -> dict[str, Any]:
    config = protocol(source, browser)
    for name in ("hours_transfer.py", "transfer_study.py"):
        config["runner"][name] = digest(Path(__file__).with_name(name).read_bytes())
    config["schedule"] = [q.key for q in schedule()]
    return config


class Score(Schema):
    key: str
    passed: bool
    wrong: bool
    direct: bool
    reached: bool
    first_value: bool
    first_pass: bool
    calls: int
    tokens: int
    images: int
    steps: int
    screen: str
    numbered: bool
    structure: str
    first_answer: str
    answer: str


def assess(folder: Path, q: Question, entry: Entry) -> Score:
    path = folder / (q.key + ".zip")
    if q.key != entry.key or digest(path.read_bytes()) != entry.sha256:
        raise ValueError("任务顺序或轨迹摘要不符")
    view, steps = read_trace(path)
    result, profile = view.result, view.profile
    if (
        not result
        or not steps
        or not profile
        or not profile.local
        or profile.model != MODEL
        or profile.response_format != "json_object"
        or view.request != q.request()
        or not view.metrics.usage.calls
        or not steps[0].context
    ):
        raise ValueError("实验输入或配置不符")
    first = steps[0].observation
    if not first.preview or first.url != HOME or first.truncated:
        raise ValueError("列表首帧不完整")
    allowed = {f"{ORIGIN}/site/{i}" for i in range(4) if i != q.closed}
    visits = {s.observation.url for s in steps} - {HOME}
    if not visits <= set(entry.opened) <= allowed:
        raise ValueError("站点导航记录与页面不符")
    passed = view.status == Status.SUCCEEDED
    last = steps[-1]
    if passed and (
        not result.check
        or not result.check.independent
        or not result.check.passed
        or result.check.evidence != [q.name, q.expected, q.destination]
        or last.observation.url != q.destination
        or q.expected not in last.observation.text
        or q.name not in last.observation.text
        or not q.accepted(result.answer)
        or not last.decision
        or last.decision.action.tool != Tool.FINISH
        or last.decision.action.value != result.answer
        or (q.available and (not entry.opened or entry.opened[-1] != q.destination))
    ):
        raise ValueError("成功判定缺少独立证据")
    wrong = any(url != q.destination for url in entry.opened)
    answers = [
        s.decision.action.value
        for s in steps
        if s.decision and s.decision.action.tool == Tool.FINISH
    ]
    first_answer = answers[0] if answers else ""
    body = first.model_dump_json(exclude={"unnumbered", "channels", "rationale"})
    return Score(
        key=q.key,
        passed=passed,
        wrong=wrong,
        direct=passed and not wrong and len(steps) == (2 if q.available else 1),
        reached=q.destination in visits if q.available else not entry.opened,
        first_value=q.single_value(first_answer),
        first_pass=passed and len(answers) == 1,
        calls=view.metrics.usage.calls,
        tokens=view.metrics.usage.tokens,
        images=view.metrics.usage.images,
        steps=len(steps),
        screen=digest(first.preview),
        numbered=bool(steps[0].usage.images),
        structure=digest(body.encode()),
        first_answer=first_answer,
        answer=result.answer,
    )


def read(folder: Path, source: str, partial: bool = False) -> list[Score]:
    spec = json.loads((folder / "protocol.json").read_bytes())
    if not spec["browser"] or spec != plan(source, spec["browser"]):
        raise ValueError("源码、题目、配置或评测脚本与归档不符")
    raw = (folder / "runs.jsonl").read_bytes()
    entries = [Entry.model_validate_json(line) for line in raw.splitlines()]
    cases = schedule()
    count = len(entries)
    if (
        (raw and not raw.endswith(b"\n"))
        or count > len(cases)
        or (not partial and count != len(cases))
    ):
        raise ValueError("轨迹数量或文件结尾不完整")
    return [assess(folder, q, e) for q, e in zip(cases[:count], entries, strict=True)]


async def collect(
    folder: Path,
    q: Question,
    browser: Browser,
    model: ModelConfig,
    client: httpx.AsyncClient,
) -> Entry:
    request = q.request()
    with TemporaryDirectory() as temp:
        ledger = Journal(Path(temp))
        run = ledger.create(request, model=model)
        ledger.transition(run.id, Status.RUNNING)
        agent = AgentLoop(run.id, request, Recorder(ledger, run.id))
        async with environment(browser, q) as env:
            try:
                async with asyncio.timeout(request.budget.seconds):
                    result = await agent.drive(env, ModelPlanner(model, client))
            except TimeoutError:
                result = agent.timeout_result()
            if result.error_code in {"model_unavailable", "model_http", "browser_missing"}:
                raise RuntimeError(result.reason)
            opened = env.site.opened.copy()
        ledger.finish(result)
        payload = export(ledger, run.id, "zip")
        with (folder / (q.key + ".zip")).open("xb") as stream:
            stream.write(payload)
        return Entry(key=q.key, sha256=digest(payload), opened=opened)


async def capture(folder: Path, source: str, port: int, until: int, resume: bool) -> None:
    if source != fingerprint_code() or not 1 <= port <= 65535 or not 1 <= until <= len(schedule()):
        raise ValueError("推理源码、端口或任务数无效")
    model = ModelConfig(base_url=f"http://127.0.0.1:{port}/v1", model=MODEL)
    async with (
        chromium(Settings(model=model)) as browser,
        httpx.AsyncClient(trust_env=False) as client,
    ):
        log = folder / "runs.jsonl"
        protocol_file = folder / "protocol.json"
        if not resume:
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
            save(protocol_file, plan(source, browser.version))
            await asyncio.to_thread(log.touch, exist_ok=False)
        if json.loads(protocol_file.read_bytes()) != plan(source, browser.version):
            raise ValueError("已存在的实验配置与本次不同")
        start = len(read(folder, source, partial=True))
        if start > until:
            raise ValueError("不可回退进度")
        with log.open("a", encoding="utf-8") as stream:
            for i, q in enumerate(schedule()[start:until], start + 1):
                entry = await collect(folder, q, browser, model, client)
                s = assess(folder, q, entry)
                stream.write(entry.model_dump_json() + "\n")
                stream.flush()
                os.fsync(stream.fileno())
                print(i, q.key, s.passed, s.wrong, s.calls, s.tokens, flush=True)


def run(folder: Path, source: str, port: int, until: int, resume: bool) -> None:
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--capture",
        str(folder.resolve()),
        "--source",
        source,
        "--port",
        str(port),
        "--until",
        str(until),
    ]
    if resume:
        cmd.append("--resume")
    with reproduce.prepared_source(source) as src:
        subprocess.run(cmd, check=True, env=reproduce.verify_source(source, src))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--capture", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--source", required=True)
    parser.add_argument("--port", type=int, default=8181)
    parser.add_argument("--until", type=int, default=len(schedule()))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.source not in reproduce.SNAPSHOTS:
        parser.error("仅支持已封存的运行版本")
    if args.run:
        run(args.run, args.source, args.port, args.until, args.resume)
    else:
        asyncio.run(capture(args.capture, args.source, args.port, args.until, args.resume))


if __name__ == "__main__":
    main()
