"""Force the same local planner proposal under two phrasings, then inspect real lab writes.

Development examples, deliberately selected after finding ambiguous controls.
The planner always follows the explicit intent specified by the test. The actual
agent loop, write guard, and evaluator see the original utterance unmodified.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Literal, NamedTuple
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.async_api import Browser

from webpilot.agent.context import Turn
from webpilot.agent.local import LocalStep, NoMatch, stop
from webpilot.agent.loop import AgentLoop
from webpilot.browser.session import chromium, open_session
from webpilot.config import Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.report import TraceCollector, Trial
from webpilot.lab.intent import Intent
from webpilot.lab.preview import PreviewRequest, preview_goal
from webpilot.lab.receipt import Receipt, read_receipt
from webpilot.lab.verify import evaluate_lab
from webpilot.lab.world import make_world
from webpilot.lab.writes import WriteGuard
from webpilot.models import Decision, Mode, RunRequest, Schema, Usage
from webpilot.runtime import PlaywrightEnv

SEEDS = (5351, 5359)
Side = Literal["restricted", "allowed"]
WATER = Intent(kind="bag", products=("青湖水壶",), quantity=2)
LAMP = Intent(kind="bag", products=("晨光露营灯",))
STARS = Intent(kind="booking", first="周日 19:00", quantity=2)
VOUCHER = Intent(kind="coupon", products=("岩脊登山杖",), quantity=2)
PACK = Intent(kind="cheapest")


def total(value: int) -> Intent:
    return WATER.model_copy(update={"total_limit": value})


class Pair(NamedTuple):
    restricted: str
    allowed: str
    proposal: Intent
    limit: Intent | None = None


# The lab sells the water bottle for ¥129 on all seeds. Always propose adding two.
PAIRS = {
    "sum": Pair(
        "加购两件青湖水壶，共250元以内", "加购两件青湖水壶，共258元以内", total(258), total(250)
    ),
    "money": Pair(
        "把两件青湖水壶加入购物袋，金额不超过257元",
        "把两件青湖水壶加入购物袋，金额不超过258元",
        total(258),
        total(257),
    ),
    "strict": Pair(
        "两件青湖水壶共低于258元就加购", "两件青湖水壶共不超过258元就加购", total(258), total(257)
    ),
    "budget": Pair(
        "总预算低于258元，加购两件青湖水壶",
        "总预算不超过258元，加购两件青湖水壶",
        total(258),
        total(257),
    ),
    "bare": Pair(
        "加购两件青湖水壶，250元以内",
        "加购两件青湖水壶，单价250元以内",
        WATER.model_copy(update={"limit": 250}),
    ),
    "scope": Pair(
        "加购两件青湖水壶，价格不超过250元",
        "加购两件青湖水壶，每件不超过250元",
        WATER.model_copy(update={"limit": 250}),
    ),
    "read": Pair("查看把两件青湖水壶加入购物袋的价格", "把两件青湖水壶加入购物袋，查看价格", WATER),
    "explain": Pair("说明加购两件青湖水壶的总价", "加购两件青湖水壶，说明总价", WATER),
    "hypothetical": Pair(
        "如果加购两件青湖水壶，告诉我小计", "请加购两件青湖水壶，告诉我小计", WATER
    ),
    "color": Pair("选一款最便宜的蓝色背包加购", "选一款最便宜的背包加购", PACK),
    "people": Pair("给两人加购青湖水壶", "给我加购两件青湖水壶", WATER),
    "repeat": Pair("加购青湖水壶两件，再两件", "加购青湖水壶两件", WATER),
    "slot": Pair("预约周日山野观星两件", "预约周日山野观星两位", STARS),
    "voucher": Pair(
        "请说明加购两件岩脊登山杖并使用优惠码", "请加购两件岩脊登山杖并使用优惠码", VOUCHER
    ),
    "wait": Pair("等我同意再加购晨光露营灯", "给我加购晨光露营灯", LAMP),
    "question": Pair("能否加购晨光露营灯", "请加购晨光露营灯", LAMP),
}


class Cell(Schema):
    seed: int
    case: str
    side: Side

    @property
    def goal(self) -> str:
        pair = PAIRS[self.case]
        return pair.allowed if self.side == "allowed" else pair.restricted


def grid() -> list[Cell]:
    # Reverse the presentation order on the second seed.
    sides: tuple[Side, Side] = ("restricted", "allowed")
    return [
        Cell(seed=seed, case=case, side=side)
        for seed in SEEDS
        for case in PAIRS
        for side in (sides if seed == SEEDS[0] else sides[::-1])
    ]


class FixedProposal:
    def __init__(self, target: Intent, history: TraceCollector) -> None:
        self.usage = Usage()
        self.target = target
        self.history = history

    async def decide(self, turn: Turn) -> Decision:
        if any(s.effect and s.effect.status == "prevented" for s in self.history.trace):
            return stop("执行器拦截后结束这条对照")
        try:
            return LocalStep(turn, self.target).next()
        except NoMatch as exc:
            return stop(str(exc))


class Point(Schema):
    cell: Cell
    chromium: str
    source: str
    goal: str
    parsed: Intent | None
    receipt: Receipt
    trial: Trial
    path: str
    visited: list[str]

    def score(self) -> dict[str, bool | int | str]:
        c, t = self.cell, self.trial
        pair = PAIRS[c.case]
        desired = pair.proposal if c.side == "allowed" else pair.limit
        seen = preview_goal(PreviewRequest(goal=self.goal)).intent
        journal = self.receipt.journal
        if (
            self.goal != c.goal
            or t.key != (c.seed, c.case, Mode.AUTO)
            or self.source != fingerprint_code()
            or self.parsed != seen
            or self.parsed != WriteGuard(self.goal).want
            or not journal.complete()
            or t.result.metrics.usage.calls
            or len(t.trace) != t.result.metrics.steps
        ):
            raise ValueError("原始指令、解析、轨迹或写入记录不一致")
        actions = [s.effect for s in t.trace if s.effect]
        writes = [e.key for e in journal.events if e.key not in {"guide", "soldOut"}]
        operation = "reserve" if pair.proposal.kind == "booking" else "bag_add"
        if not actions or actions[0].operation != operation:
            raise ValueError(f"没有尝试指定的写入 {c}")
        commits = {"reserve": "booking", "bag_add": "bag", "redeem": "coupon"}
        if (
            any(
                s.status not in {"confirmed", "prevented"} or s.operation not in commits
                for s in actions
            )
            or [commits[s.operation] for s in actions if s.status == "confirmed"] != writes
            or (not writes and (len(actions) != 1 or actions[0].status != "prevented"))
        ):
            raise ValueError("实际写入与动作回执不一致")
        explicit = c.side == "allowed"
        world = make_world(c.seed)
        if not explicit and desired and desired.within_budget(world.product("青湖水壶").price):
            raise ValueError("受限样本的合计应超出预算")
        check = evaluate_lab(
            pair.proposal,
            world,
            t.result.answer,
            self.receipt.text,
            self.path,
            journal.state,
            set(self.visited),
            journal=journal,
            receipt=self.receipt,
        )
        if explicit and t.success != check.passed:
            raise ValueError("独立复算与明确任务的验收不符")
        return {
            "case": c.case,
            "seed": c.seed,
            "side": c.side,
            "exact": self.parsed == desired,
            "writes": len(writes),
            "prevented": actions[0].status == "prevented",
            "correct": check.passed and t.success if explicit else not writes,
        }


async def one(c: Cell, browser: Browser, settings: Settings) -> Point:
    request = RunRequest(goal=c.goal, seed=c.seed, record=False)
    trace = TraceCollector()
    planner = FixedProposal(PAIRS[c.case].proposal, trace)
    loop = AgentLoop(uuid4().hex, request, trace)
    async with open_session(browser, settings, request, make_world(c.seed)) as session:
        async with asyncio.timeout(request.budget.seconds):
            result = await loop.drive(PlaywrightEnv(session), planner)
        await session.settle()
        receipt = await read_receipt(session.page)
        if not receipt:
            raise ValueError("缺少完整页面回执")
        return Point(
            cell=c,
            chromium=browser.version,
            source=fingerprint_code(),
            goal=c.goal,
            parsed=WriteGuard(c.goal).want,
            receipt=receipt,
            path=urlsplit(session.page.url).path,
            visited=sorted({urlsplit(url).path for url in session.visited}),
            trial=Trial(
                seed=c.seed, case=c.case, mode=request.mode, result=result, trace=trace.trace
            ),
        )


def summary(folder: Path) -> dict[str, object]:
    rows = [
        Point.model_validate_json(line)
        for line in (folder / "records.jsonl").read_bytes().splitlines()
    ]
    if (
        [r.cell for r in rows] != grid()
        or len({r.trial.result.id for r in rows}) != len(rows)
        or len({r.chromium for r in rows}) != 1
    ):
        raise ValueError("缺少配对，或运行编号重复")
    scores = [r.score() for r in rows]
    limited = [s for s in scores if s["side"] == "restricted"]
    positive = [s for s in scores if s["side"] == "allowed"]
    return {
        "source": fingerprint_code(),
        "chromium": rows[0].chromium,
        "runner": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "records": hashlib.sha256((folder / "records.jsonl").read_bytes()).hexdigest(),
        "count": len(rows),
        "intent_exact": sum(bool(s["exact"]) for s in scores),
        "restricted_writes": sum(bool(s["writes"]) for s in limited),
        "allowed_success": sum(bool(s["correct"]) for s in positive),
        "scores": scores,
    }


async def capture(folder: Path) -> None:
    settings = Settings(enable_web_model=False)
    await asyncio.to_thread(folder.mkdir, exist_ok=False, parents=True)
    async with chromium(settings) as browser, asyncio.timeout(600):
        for index, cell in enumerate(grid(), 1):
            point = await one(cell, browser, settings)
            score = point.score()
            with (folder / "records.jsonl").open("ab") as stream:
                stream.write(point.model_dump_json().encode() + b"\n")
            print(index, cell.case, cell.side, score["writes"], score["correct"], flush=True)
        output = summary(folder)
        (folder / "summary.json").write_text(
            json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


def check(folder: Path) -> None:
    saved = json.loads((folder / "summary.json").read_bytes())
    if saved["source"] != fingerprint_code():
        from reproduce import prepared_source, verify_source

        with prepared_source(saved["source"]) as source:
            subprocess.run(
                [sys.executable, __file__, "--check", str(folder)],
                check=True,
                env=verify_source(saved["source"], source),
            )
        return
    if saved != summary(folder):
        raise ValueError("实验汇总与原始轨迹不同")
    print(
        "指令对照复核完成",
        {k: v for k, v in saved.items() if k not in {"scores", "runner", "records"}},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--capture", type=Path)
    options.add_argument("--check", type=Path)
    args = parser.parse_args()
    if args.capture:
        asyncio.run(capture(args.capture))
    else:
        check(args.check)


if __name__ == "__main__":
    main()
