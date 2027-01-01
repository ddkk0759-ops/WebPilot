"""Measure read_page on matched synthetic documents. No screenshots, planner or navigation."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import inspect
import json
import math
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, TypedDict

from playwright.async_api import async_playwright

from webpilot.browser.perception import read_page
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Mode

GOAL = "请点击查看馆藏，先查看匹配作者林青的书目详情。"
PAGES = {
    "form": '<div><h1>筛选</h1><input type=text placeholder="书名"><button>下一页</button></div>'
    * 6,
    "cards": "<article><h2>春天来临</h2><p>林青 · 译本第二版</p><span>随笔集</span><button>详情</button></article>"
    * 18,
    "long": "".join(f"<div><p>第{i}条</p><button>进入{i}</button></div>" for i in range(600)),
    "article": "".join(f"<div><p>第{i}条</p><span>图文{i}</span></div>" for i in range(450))
    + "<button>导航</button>",
    "pointers": "<style>span {cursor:pointer}</style>"
    + "".join(f"<span>入口{i}</span> " for i in range(44))
    + "<span id=real>查看馆藏</span>",
    "plain": "<button>返回</button> <span>其他</span><span id=real>查看馆藏</span>",
}
ROUNDS = 4
REPEATS = 12
WARMUPS = 3


class ReadOptions(TypedDict, total=False):
    goal: str


async def measure(round_number: int) -> dict[str, Any]:
    result: dict[str, Any] = {}
    options: ReadOptions = (
        {"goal": GOAL} if "goal" in inspect.signature(read_page).parameters else {}
    )
    names = list(PAGES)
    order = names[round_number:] + names[:round_number]
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            for name in order:
                tab = await browser.new_page(viewport={"width": 1100, "height": 720})
                await tab.set_content(PAGES[name])
                await tab.evaluate("""() => document.querySelector('#real')?.addEventListener(
                    'click', () => {document.title = "unexpected click"})""")
                values = []
                targets = set()
                sizes = set()
                for step in range(WARMUPS + REPEATS):
                    start = time.perf_counter_ns()
                    obs, _ = await read_page(tab, Mode.AUTO, [], **options)
                    elapsed = time.perf_counter_ns() - start
                    if step >= WARMUPS:
                        values.append(elapsed)
                    targets.add(sum(e.visible and e.name == "查看馆藏" for e in obs.elements))
                    sizes.add(len(obs.elements))
                if await tab.title() or len(targets) != 1 or len(sizes) != 1:
                    raise ValueError("页面被激活或候选不稳定")
                result[name] = dict(nanoseconds=values, targets=targets.pop(), controls=sizes.pop())
                await tab.close()
            return dict(
                browser=browser.version, round=round_number, source=fingerprint_code(), pages=result
            )
        finally:
            await browser.close()


def collect() -> list[dict[str, Any]]:
    from reproduce import V3, prepared_source, verify_source

    blocks = []
    for index in range(ROUNDS):
        versions = [V3, fingerprint_code()]
        for source in versions[:: (-1 if index % 2 else 1)]:
            with prepared_source(source) as base:
                print("测量", index + 1, source[:12], flush=True)
                env = verify_source(source, base)
                data = subprocess.check_output(
                    [sys.executable, str(Path(__file__).resolve()), "--round", str(index)], env=env
                )
                blocks.append(json.loads(data))
    return blocks


def summary(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    from reproduce import V3, prepared_source, verify_source

    if len(blocks) != ROUNDS * 2 or len({b["browser"] for b in blocks}) != 1:
        raise ValueError("组数或浏览器不一致")
    candidate: str = blocks[1]["source"]
    if candidate == V3:
        raise ValueError("没有可对比的新版本")
    for source in (V3, candidate):
        with prepared_source(source) as base:
            verify_source(source, base)
    for i, b in enumerate(blocks):
        if (
            b["round"] != i // 2
            or set(b["pages"]) != set(PAGES)
            or b["source"] != (V3 if i % 4 in (0, 3) else candidate)
        ):
            raise ValueError("测量顺序或版本有误")
    rows = {}
    for name in PAGES:
        row = {}
        for label, code in (("v3", V3), ("candidate", candidate)):
            samples = [b["pages"][name] for b in blocks if b["source"] == code]
            sizes = {s["controls"] for s in samples}
            targets = {s["targets"] for s in samples}
            values = sorted(v / 1_000_000 for s in samples for v in s["nanoseconds"])
            if (
                len(sizes) != 1
                or len(targets) != 1
                or values[0] <= 0
                or any(len(s["nanoseconds"]) != REPEATS for s in samples)
            ):
                raise ValueError("测量不完整或得到的控件不一致")
            row[label] = dict(
                count=len(values),
                controls=sizes.pop(),
                targets=targets.pop(),
                median_ms=round(statistics.median(values), 2),
                p95_ms=round(values[math.ceil(len(values) * 0.95) - 1], 2),
            )
        rows[name] = row
    return dict(
        runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        candidate=candidate,
        baseline=V3,
        browser=blocks[0]["browser"],
        rounds=ROUNDS,
        warmups=WARMUPS,
        rows=rows,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--round", type=int, help=argparse.SUPPRESS)
    group.add_argument("--out", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    if args.round is not None:
        print(json.dumps(asyncio.run(measure(args.round))))
        return
    if args.check:
        data = json.loads((args.check / "timings.json").read_bytes())
        if summary(data) != json.loads((args.check / "summary.json").read_bytes()):
            raise ValueError("汇总与原始测量不符")
        print("已复算", len(PAGES) * ROUNDS * 2 * REPEATS, "次页面观察")
    else:
        args.out.mkdir(parents=True)
        data = collect()
        (args.out / "timings.json").write_text(json.dumps(data, indent=2) + "\n")
        (args.out / "summary.json").write_text(json.dumps(summary(data), indent=2) + "\n")


if __name__ == "__main__":
    main()
