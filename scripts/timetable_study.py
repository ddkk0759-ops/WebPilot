"""Collect and independently rescore paired timetable lookups on pinned local engines."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
import reproduce
from directory_site import HOME, ORIGIN
from directory_study import MODEL, Entry, digest, protocol, save
from playwright.async_api import Browser
from timetable_site import LAYOUTS, Question, environment, schedule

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
    result = protocol(source, browser)
    for name in ("timetable_site.py", "timetable_study.py"):
        result["runner"][name] = digest(Path(__file__).with_name(name).read_bytes())
    result["schedule"] = [q.key for q in schedule()]
    return result


class Score(Schema):
    key: str
    uid: str
    passed: bool
    direct: bool
    wrong: bool
    reached: bool
    first_answer: str
    first_page: str
    first: str
    answer: str
    images: int
    calls: int
    tokens: int
    steps: int
    retries: int
    error: str
    listed: str
    screen: str
    numbered: bool


def first_choice(q: Question, url: str, text: str) -> str:
    """Separate literal matches from answers accepted on the intended page."""
    if not url:
        return "no_answer"
    if url != q.destination:
        return "off_page"
    if text.strip() == q.expected:
        return "exact"
    clocks = re.findall(r"(?<![\d:：])([01]?\d|2[0-3])[:：]([0-5]\d)(?![\d:：])", text)
    if len(clocks) == 1:
        hour, minutes = clocks[0]
        value = f"{int(hour):02}:{minutes}"
        cells = q.board.slots[q.index]
        if value in cells:
            return ("literal", "field", "day", "both")[cells.index(value) ^ q.cell]
    return "other"


def assess(folder: Path, q: Question, entry: Entry) -> Score:
    path = folder / (q.key + ".zip")
    if q.key != entry.key or digest(path.read_bytes()) != entry.sha256:
        raise ValueError("任务顺序或归档摘要不符")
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
        raise ValueError("输入、模型或运行记录不符")
    initial = steps[0].observation
    if (
        not initial.preview
        or initial.url != HOME
        or initial.truncated
        or q.expected in initial.text
    ):
        raise ValueError("列表首帧不完整或提前透露了时刻")
    visits = {s.observation.url for s in steps} - {HOME}
    if not visits <= set(entry.opened) <= {f"{ORIGIN}/site/{i}" for i in range(4)}:
        raise ValueError("站点导航记录与页面不符")
    answers = [
        (s.observation.url, s.decision.action.value)
        for s in steps
        if s.decision and s.decision.action.tool == Tool.FINISH
    ]
    url, text = answers[0] if answers else ("", "")
    passed = view.status == Status.SUCCEEDED
    last = steps[-1]
    if passed and (
        not result.check
        or not result.check.independent
        or not result.check.passed
        or result.check.evidence != q.evidence()
        or last.observation.url != q.destination
        or not entry.opened
        or entry.opened[-1] != q.destination
        or result.answer.strip() != q.expected
        or not last.decision
        or last.decision.action.tool != Tool.FINISH
        or last.decision.action.value != result.answer
        or any(s not in last.observation.text for s in q.evidence()[:-1])
    ):
        raise ValueError("通过的任务缺少地点、日期、字段或时刻证据")
    wrong = any(u != q.destination for u in entry.opened)
    return Score(
        key=q.key,
        uid=result.id,
        passed=passed,
        direct=passed and not wrong and len(steps) == 2 and entry.opened == [q.destination],
        wrong=wrong,
        reached=q.destination in visits,
        first_answer=text,
        first_page=url,
        first=first_choice(q, url, text),
        answer=result.answer,
        images=view.metrics.usage.images,
        calls=view.metrics.usage.calls,
        tokens=view.metrics.usage.tokens,
        steps=len(steps),
        retries=max(0, len(answers) - 1),
        error=result.error_code or "",
        listed=digest(
            initial.model_dump_json(exclude={"unnumbered", "channels", "rationale"}).encode()
        ),
        screen=digest(initial.preview),
        numbered=bool(steps[0].usage.images),
    )


def read(folder: Path, source: str, partial: bool = False) -> list[Score]:
    spec = json.loads((folder / "protocol.json").read_bytes())
    if not spec["browser"] or spec != plan(source, spec["browser"]):
        raise ValueError("引擎、题目、采集脚本或环境有变化")
    data = (folder / "runs.jsonl").read_bytes()
    entries = [Entry.model_validate_json(line) for line in data.splitlines()]
    cases = schedule()
    if (
        (data and not data.endswith(b"\n"))
        or len(entries) > len(cases)
        or (not partial and len(entries) != len(cases))
    ):
        raise ValueError("任务数量或文件结尾不符")
    scores = [assess(folder, q, e) for q, e in zip(cases[: len(entries)], entries, strict=True)]
    if len({s.uid for s in scores}) != len(entries):
        raise ValueError("同一次运行被重复使用")
    lists: dict[int, str] = {}
    images: dict[tuple[int, bool], str] = {}
    for q, s in zip(cases[: len(entries)], scores, strict=True):
        if (
            lists.setdefault(q.topic, s.listed) != s.listed
            or images.setdefault((q.topic, s.numbered), s.screen) != s.screen
        ):
            raise ValueError("同一主题的初始页面不一致")
    return scores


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
                print(i, q.key, s.passed, s.first, s.calls, s.tokens, flush=True)


def check(folder: Path, source: str) -> None:
    rows = read(folder, source)
    print("版式 样本 通过 直接 到达 误入 首答精确 其他日期 其他字段 两者都错 图片 调用 Token")
    for layout in (*LAYOUTS, "all"):
        part = [s for s in rows if layout == "all" or s.key.startswith(layout + "-")]
        print(
            layout,
            len(part),
            *(sum(getattr(s, k) for s in part) for k in ("passed", "direct", "reached", "wrong")),
            *(sum(s.first == label for s in part) for label in ("exact", "day", "field", "both")),
            *(sum(getattr(s, k) for s in part) for k in ("images", "calls", "tokens")),
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--source", default=None)
    parser.add_argument("--port", type=int, default=8181)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--until", type=int, default=len(schedule()))
    args = parser.parse_args()
    if args.check:
        if args.resume or args.source or args.until != len(schedule()):
            parser.error("复算时从报告读取完整配置")
        source = json.loads((args.check / "protocol.json").read_bytes())["source"]
    else:
        source = args.source or reproduce.V5_FRAGMENTS
    if source not in reproduce.SNAPSHOTS:
        parser.error("仅支持已封存的引擎版本")
    if source != fingerprint_code():
        with reproduce.prepared_source(source) as src:
            subprocess.run(
                [sys.executable, __file__, *sys.argv[1:]],
                check=True,
                env=reproduce.verify_source(source, src),
            )
        return
    if args.run:
        asyncio.run(capture(args.run, source, args.port, args.until, args.resume))
        if args.until < len(schedule()):
            return
    check(args.check or args.run, source)


if __name__ == "__main__":
    main()
