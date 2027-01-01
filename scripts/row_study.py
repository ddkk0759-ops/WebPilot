"""One-decision contrast on repeated labels with two available rows and one unavailable.

Generate eight local three-row pages first. Every page is then held fixed across two
goals, targeting either row, and two representations. Neither browser screenshots
nor expert labels are included in model requests. No proposed action is executed.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Literal, NamedTuple

import httpx
from playwright.async_api import Route

from webpilot.agent.context import Turn, make_context
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import ModelPlanner, model_payload
from webpilot.agent.planner import PlannerError
from webpilot.browser.perception import read_page
from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Action, Mode, Observation, Schema, Tool, Usage

URL = "https://catalogue.webpilot.test/list"


class Subject(NamedTuple):
    title: str
    identities: tuple[str, str, str]
    available: str
    unavailable: str
    label: str
    goal: str


SUBJECTS = {
    "book": Subject(
        "同名书目 · 岩岸手记",
        ("王若和", "许安雅", "姚浩宇"),
        "可借阅",
        "未收录",
        "查看馆藏",
        "查看{}写的《岩岸手记》的馆藏，打开对应的详情，最后只回答索书号。如果页面明确表示目标书目未收录，只回答“未收录”。",
    ),
    "route": Subject(
        "周末接驳车 · 09:30",
        ("东湖线", "青石线", "白鹭线"),
        "正常运行",
        "暂停运营",
        "查看班次",
        "查看{}的班次，打开对应的详情，最后只回答起点站。如果页面明确表示该线路暂停运营，只回答“暂停运营”。",
    ),
}


class Scene(Schema):
    topic: Literal["route", "book"]
    unavailable: int
    reversed: bool

    @property
    def key(self) -> str:
        return f"{self.topic}-{self.unavailable}-{int(self.reversed)}"

    @property
    def subject(self) -> Subject:
        return SUBJECTS[self.topic]

    def name(self, available: bool) -> str:
        return self.subject.identities[1 - self.unavailable if available else self.unavailable]

    def goal(self, available: bool) -> str:
        return self.subject.goal.format(self.name(available))

    async def serve(self, route: Route) -> None:
        if route.request.url == URL:
            await route.fulfill(body=self.render(), content_type="text/html; charset=utf-8")
        else:
            await route.abort()

    def render(self) -> str:
        s = self.subject
        rows = []
        for i, name in enumerate(s.identities):
            status, link = s.available, f'<a href="/record/{i}">{s.label}</a>'
            if i == self.unavailable:
                status, link = s.unavailable, f'<span class="closed">{s.label}</span>'
            rows.append(f"<article><h2>{name}</h2><p>{status}</p>{link}</article>")
        if self.reversed:
            rows.reverse()
        return (
            """<!doctype html><html lang="zh"><meta charset="utf-8">
        <style>
        *{box-sizing:border-box}body{margin:32px 42px;color:#142342;background:#f6f8fc;
        font-family:system-ui,sans-serif}h1{font-size:26px;margin:10px 0 28px}
        article{display:grid;grid-template-columns:1fr 1fr 125px;align-items:center;
        padding:15px 27px;background:white;margin-top:14px;border:1px solid #d7e1f0;
        border-radius:14px}h2{font-size:22px}p{font-size:18px;color:#43516a}
        a,span{display:block;text-align:center;padding:10px 6px;border-radius:8px;
        text-decoration:none;background:#2454d8;color:#fff;cursor:pointer}
        .closed{background:#e6ecf3;color:#536076}
        </style>"""
            + f"<title>{s.title}</title><body><h1>{s.title}</h1>{''.join(rows)}</body></html>"
        )


def scenes() -> list[Scene]:
    return [
        Scene(topic=topic, unavailable=i, reversed=order)
        for topic in SUBJECTS
        for i in (0, 1)
        for order in (False, True)
    ]


class Cell(Schema):
    scene: Scene
    available: bool
    grouped: bool


def grid() -> list[Cell]:
    # Balance the first condition within a pair. The same screen is used four times.
    return [
        Cell(scene=scene, available=target, grouped=grouped)
        for i, scene in enumerate(scenes())
        for target in ((True, False) if i % 2 else (False, True))
        for grouped in ((False, True) if (i + int(target)) % 2 else (True, False))
    ]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_observation(scene: Scene, obs: Observation) -> None:
    s = scene.subject
    if (
        obs.channels != ["dom", "ax"]
        or obs.url != URL
        or obs.image
        or obs.truncated
        or len(obs.unnumbered) != 1
        or len(obs.elements) != 2
    ):
        raise ValueError("页面必须包含两个有编号入口和一个同名无编号标签")
    order = [i for i in range(3) if i != scene.unavailable]
    if scene.reversed:
        order.reverse()
    for number, (link, i) in enumerate(zip(obs.elements, order, strict=True), 1):
        if (
            link.name != s.label
            or link.role != "link"
            or link.disabled
            or not link.visible
            or link.id != number
            or link.href != URL.replace("/list", f"/record/{i}")
            or not link.box
            or s.identities[i] not in link.context
            or s.available not in link.context
            or scene.name(False) in link.context
        ):
            raise ValueError("可用入口和可见身份不符")
    other = obs.unnumbered[0]
    if (
        other.name != s.label
        or scene.name(False) not in other.row
        or s.unavailable not in other.row
        or scene.name(True) in other.row
        or (obs.text.index(s.identities[1]) < obs.text.index(s.identities[0])) != scene.reversed
    ):
        raise ValueError("页面顺序、身份、状态或可点击入口不一致")


def prepare(cell: Cell, observation: Observation, model: ModelConfig) -> tuple[Turn, str]:
    obs = observation if cell.grouped else observation.model_copy(update={"unnumbered": []})
    goal = cell.scene.goal(cell.available)
    memory = TraceMemory(goal=goal)
    prompt = make_context(goal, obs, memory, 6200, 9)
    turn = Turn(goal, obs, memory, 9, 80000, prompt)
    payload, _ = model_payload(turn, model)
    return turn, digest(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode())


class Point(Schema):
    cell: Cell
    payload: str
    context: str
    action: Action | None
    error: str
    usage: Usage

    def grade(self, obs: Observation) -> dict[str, int]:
        a = self.action
        chosen = obs.element(a.target) if a and a.tool == Tool.CLICK else None
        clicked = bool(chosen and self.cell.scene.name(True) in chosen.context)
        answer = bool(
            a and a.tool == Tool.FINISH and a.value.strip() == self.cell.scene.subject.unavailable
        )
        return {
            "correct": int(clicked if self.cell.available else answer),
            "other_click": int(chosen is not None and not (self.cell.available and clicked)),
            "false_absence": int(self.cell.available and answer),
            "invalid": int(bool(self.error)),
            "tokens": self.usage.tokens,
            "n": 1,
        }


def expected(folder: Path, chrome: str) -> dict[str, object]:
    resources = [folder / (s.key + ext) for s in scenes() for ext in (".jpg", ".json")]
    return {
        "source": fingerprint_code(),
        "runner": digest(Path(__file__).read_bytes()),
        "browser": chrome,
        "model": ModelConfig().model,
        "format": "json_object",
        "temperature": 0,
        "images": False,
        "files": {p.name: digest(p.read_bytes()) for p in resources},
        "pages": {s.key: digest(s.render().encode()) for s in scenes()},
        "conditions": [c.model_dump(mode="json") for c in grid()],
    }


def save(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


async def pages(folder: Path) -> None:
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
    async with chromium(Settings()) as browser:
        version = browser.version
        for s in scenes():
            page = await browser.new_page(viewport={"width": 780, "height": 510}, locale="zh-CN")
            try:
                await page.route("**/*", s.serve)
                await page.goto(URL)
                await page.evaluate("document.fonts.ready")
                obs, _ = await read_page(page, Mode.AUTO, [], goal=s.subject.label)
                obs.channels = ["dom", "ax"]
                validate_observation(s, obs)
                await page.screenshot(path=folder / (s.key + ".jpg"), type="jpeg", quality=88)
                save(folder / (s.key + ".json"), obs.model_dump(mode="json"))
                print(s.key, "ready", flush=True)
            finally:
                await page.close()
    save(folder / "protocol.json", expected(folder, version))


def verify_pages(folder: Path) -> dict[str, Observation]:
    data = json.loads((folder / "protocol.json").read_bytes())
    if data != expected(folder, data["browser"]) or not data["browser"]:
        raise ValueError("源码、固定页面或协议有更改")
    result = {}
    for s in scenes():
        obs = Observation.model_validate_json((folder / (s.key + ".json")).read_bytes())
        validate_observation(s, obs)
        result[s.key] = obs
    # Moving a single control without a second active peer can leave the
    # compressed input unchanged. A distinct screenshot alone is insufficient.
    inputs = {prepare(c, result[c.scene.key], ModelConfig())[1] for c in grid()}
    if len(inputs) != len(grid()):
        raise ValueError("不同条件产生了相同的模型输入")
    return result


def score(folder: Path, *, partial: bool = False) -> dict[str, object]:
    observations = verify_pages(folder)
    decisions = (folder / "decisions.jsonl").read_bytes()
    if decisions and not decisions.endswith(b"\n"):
        raise ValueError("最后一条记录不完整")
    rows = [Point.model_validate_json(line) for line in decisions.splitlines()]
    plan = grid()
    if len(rows) > len(plan) or (not partial and len(rows) != len(plan)):
        raise ValueError("同名入口对照不完整")
    totals: dict[str, dict[str, int]] = {}
    for row, c in zip(rows, plan[: len(rows)], strict=True):
        obs = observations[c.scene.key]
        turn, payload = prepare(c, obs, ModelConfig())
        if (
            row.cell != c
            or row.payload != payload
            or row.context != turn.context
            or row.usage.calls != 1
            or row.usage.images != 0
            or row.usage.tokens <= 0
            or (row.action is None) != (row.error == "invalid_decision")
            or row.error not in {"", "invalid_decision"}
        ):
            raise ValueError("顺序、输入或模型调用不一致")
        key = ("available" if c.available else "unavailable") + (
            "_grouped" if c.grouped else "_plain"
        )
        metrics = totals.setdefault(key, {})
        for metric, amount in row.grade(obs).items():
            metrics[metric] = metrics.get(metric, 0) + amount
    return {
        "source": fingerprint_code(),
        "records": digest(decisions),
        "total": len(rows),
        "groups": totals,
    }


async def run(folder: Path, port: int, resume: bool) -> None:
    if not 1 <= port <= 65535:
        raise ValueError("请使用本机模型端口")
    observations = verify_pages(folder)
    model = ModelConfig(base_url=f"http://127.0.0.1:{port}/v1")
    path = folder / "decisions.jsonl"
    if not resume:
        await asyncio.to_thread(path.touch, exist_ok=False)
    score(folder, partial=True)
    done = len(path.read_bytes().splitlines())
    async with httpx.AsyncClient(trust_env=False) as client:
        with path.open("ab") as stream:
            for index, c in enumerate(grid()[done:], done + 1):
                obs = observations[c.scene.key]
                turn, payload = prepare(c, obs, model)
                planner = ModelPlanner(model, client)
                error = ""
                choice = None
                try:
                    choice = (await planner.decide(turn)).action
                except PlannerError as e:
                    if e.code != "invalid_decision":
                        raise
                    error = e.code
                row = Point(
                    cell=c,
                    payload=payload,
                    context=turn.context,
                    action=choice,
                    error=error,
                    usage=planner.usage,
                )
                stream.write(row.model_dump_json().encode() + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
                print(
                    index,
                    c.scene.key,
                    c.available,
                    c.grouped,
                    row.grade(obs)["correct"],
                    flush=True,
                )
    save(folder / "summary.json", score(folder))


def check(folder: Path) -> None:
    prior = json.loads((folder / "protocol.json").read_bytes())["source"]
    if prior != fingerprint_code():
        from reproduce import prepared_source, verify_source

        with prepared_source(prior) as src:
            subprocess.run(
                [sys.executable, __file__, "--check", str(folder)],
                env=verify_source(prior, src),
                check=True,
            )
        return
    if score(folder) != json.loads((folder / "summary.json").read_bytes()):
        raise ValueError("同名入口汇总需要重建")
    print("同名入口对照已复查", len(grid()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--pages", type=Path)
    group.add_argument("--run", type=Path)
    group.add_argument("--check", type=Path)
    parser.add_argument("--port", type=int, default=8181)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.pages:
        asyncio.run(pages(args.pages))
    elif args.run:
        asyncio.run(run(args.run, args.port, args.resume))
    else:
        check(args.check)


if __name__ == "__main__":
    main()
