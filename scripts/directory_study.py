"""Paired browser trajectories on three new opening-hours pages.

Each version must run under its own Python import path. Captures are append-only.
Offline checks read the archives without contacting a browser or model.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
from directory_site import HOME, ORIGIN, Visit, environment, schedule
from playwright.async_api import Browser
from reproduce import V4_DIRECT, V5_SPOKEN

from webpilot.agent.loop import AgentLoop
from webpilot.agent.model import ModelPlanner
from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Schema, Status, Tool
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import export
from webpilot.web.trace import read_trace

SOURCES = {"v4": V4_DIRECT, "v5": V5_SPOKEN}
MODEL = "qwen3-vl-4b"


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def protocol(source: str, browser: str) -> dict[str, Any]:
    files = [Path(__file__), Path(__file__).with_name("directory_site.py")]
    return {
        "source": source,
        "browser": browser,
        "model": MODEL,
        "runner": {p.name: digest(p.read_bytes()) for p in files},
        "schedule": [v.key for v in schedule()],
        "format": "json_object",
        "temperature": 0,
    }


class Entry(Schema):
    key: str
    sha256: str
    opened: list[str]


class Score(Schema):
    key: str
    passed: bool
    direct: bool
    wrong_site: bool
    invalid: int
    prevented: int
    steps: int
    calls: int
    tokens: int
    first: str
    screen: str
    answer: str


def assess(folder: Path, visit: Visit, entry: Entry) -> Score:
    path = folder / (visit.key + ".zip")
    if entry.key != visit.key or digest(path.read_bytes()) != entry.sha256:
        raise ValueError("轨迹与计划顺序或内容不符")
    view, steps = read_trace(path)
    first = steps[0].observation if steps else None
    if (
        not view.profile
        or not view.profile.local
        or view.profile.model != MODEL
        or view.profile.response_format != "json_object"
        or view.request != visit.request()
        or not view.result
        or not first
        or first.url != HOME
        or not first.preview
        or not view.metrics.usage.calls
        or not steps[0].context
    ):
        raise ValueError("运行输入或首帧不符")
    known = {f"{ORIGIN}/site/{i}" for i in range(4) if i != visit.shift}
    visited = [s.observation.url for s in steps if s.observation.url != HOME]
    if any(url not in known for url in visited + entry.opened) or not set(visited) <= set(
        entry.opened
    ):
        raise ValueError("详情页和站点记录不一致")
    passed = view.status == Status.SUCCEEDED
    last = steps[-1]
    result = view.result
    if passed and (
        not result.check
        or not result.check.passed
        or not result.check.independent
        or result.check.evidence != [visit.name, visit.expected, visit.destination]
        or last.observation.url != visit.destination
        or any(t not in last.observation.text for t in (visit.name, visit.expected))
        or not visit.correct(result.answer)
        or not last.decision
        or last.decision.action.tool != Tool.FINISH
        or last.decision.action.value != result.answer
        or (visit.available and (not entry.opened or entry.opened[-1] != visit.destination))
    ):
        raise ValueError("通过的任务缺少正确地点或答案证据")
    wrong = any(url != visit.destination for url in entry.opened)
    direct = passed and not wrong and len(steps) == (2 if visit.available else 1)
    return Score(
        key=visit.key,
        passed=passed,
        direct=direct,
        wrong_site=wrong,
        invalid=sum(s.outcome.code == "invalid_decision" for s in steps),
        prevented=sum(s.outcome.code == "precondition" for s in steps),
        calls=view.metrics.usage.calls,
        tokens=view.metrics.usage.tokens,
        steps=len(steps),
        first=digest(first.model_dump_json().encode()),
        screen=digest(first.preview),
        answer=result.answer,
    )


def read(folder: Path, source: str, *, partial: bool = False) -> list[Score]:
    plan = json.loads((folder / "protocol.json").read_bytes())
    if not plan["browser"] or plan != protocol(source, plan["browser"]):
        raise ValueError("记录的版本、评测代码或推理配置已变化")
    data = (folder / "runs.jsonl").read_bytes()
    entries = [Entry.model_validate_json(line) for line in data.splitlines()]
    cases = schedule()
    if (
        (data and not data.endswith(b"\n"))
        or len(entries) > len(cases)
        or (not partial and len(entries) != len(cases))
    ):
        raise ValueError("实验记录不完整")
    return [assess(folder, v, e) for v, e in zip(cases[: len(entries)], entries, strict=True)]


async def collect(
    folder: Path, v: Visit, browser: Browser, model: ModelConfig, client: httpx.AsyncClient
) -> Entry:
    req = v.request()
    with TemporaryDirectory() as temporary:
        journal = Journal(Path(temporary))
        run = journal.create(req, model=model)
        journal.transition(run.id, Status.RUNNING)
        loop = AgentLoop(run.id, req, Recorder(journal, run.id))
        async with environment(browser, v) as env:
            try:
                async with asyncio.timeout(req.budget.seconds):
                    result = await loop.drive(env, ModelPlanner(model, client))
            except TimeoutError:
                result = loop.timeout_result()
            if result.error_code in {"model_unavailable", "model_http", "browser_missing"}:
                raise RuntimeError(result.reason)
            opened = env.site.opened.copy()
        journal.finish(result)
        archive = export(journal, run.id, "zip")
        with (folder / (v.key + ".zip")).open("xb") as f:
            f.write(archive)
        return Entry(key=v.key, sha256=digest(archive), opened=opened)


def save(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as f:
        f.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


async def capture(folder: Path, port: int, until: int, resume: bool) -> None:
    source = fingerprint_code()
    if (
        source not in SOURCES.values()
        or not 1 <= port <= 65535
        or not 1 <= until <= len(schedule())
    ):
        raise ValueError("仅限已登记的实验源码、本机端口和计划内任务")
    model = ModelConfig(base_url=f"http://127.0.0.1:{port}/v1", model=MODEL)
    async with (
        chromium(Settings(model=model)) as browser,
        httpx.AsyncClient(trust_env=False) as client,
    ):
        path = folder / "runs.jsonl"
        config = folder / "protocol.json"
        if not resume:
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
            save(config, protocol(source, browser.version))
            await asyncio.to_thread(path.touch, exist_ok=False)
        if json.loads(config.read_bytes()) != protocol(source, browser.version):
            raise ValueError("浏览器或协议与前次不符")
        done = read(folder, source, partial=True)
        if len(done) > until:
            raise ValueError("不能回退实验进度")
        with path.open("a", encoding="utf-8") as f:
            for v in schedule()[len(done) : until]:
                entry = await collect(folder, v, browser, model, client)
                score = assess(folder, v, entry)
                f.write(entry.model_dump_json() + "\n")
                f.flush()
                os.fsync(f.fileno())
                done.append(score)
                print(
                    len(done),
                    v.key,
                    score.passed,
                    score.wrong_site,
                    score.steps,
                    score.tokens,
                    flush=True,
                )


def compare(root: Path) -> dict[str, list[Score]]:
    groups = {arm: read(root / arm, version) for arm, version in SOURCES.items()}
    snapshots: dict[tuple[str, int], tuple[str, str]] = {}
    for scores in groups.values():
        for v, score in zip(schedule(), scores, strict=True):
            pair = (score.first, score.screen)
            if snapshots.setdefault((v.category, v.shift), pair) != pair:
                raise ValueError("只改目标或措辞时，初始页面或首帧不一致")
    return groups


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path)
    mode.add_argument("--check", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--until", type=int, default=len(schedule()))
    p.add_argument("--port", type=int, default=8181)
    args = p.parse_args()
    if args.capture:
        asyncio.run(capture(args.capture, args.port, args.until, args.resume))
    else:
        for arm, scores in compare(args.check).items():
            print(
                arm,
                len(scores),
                "通过",
                sum(s.passed for s in scores),
                "进错地点",
                sum(s.wrong_site for s in scores),
                "首轮完成",
                sum(s.direct for s in scores),
            )


if __name__ == "__main__":
    main()
