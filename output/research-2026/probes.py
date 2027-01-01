"""Reproduce the local checks in the 2026 WebPilot review. No model or public website."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from pathlib import Path
from typing import Any

from playwright.async_api import Browser

from webpilot.agent.context import Turn, make_context
from webpilot.agent.loop import AgentLoop, Events
from webpilot.agent.memory import TraceMemory
from webpilot.browser.perception import choose_channels, read_page
from webpilot.browser.session import chromium, open_session
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.gym_worker import _READ_DOM
from webpilot.lab.intent import EXPECTED, prepare_request
from webpilot.lab.verify import evaluate_lab
from webpilot.lab.world import make_world
from webpilot.models import (
    Action,
    Decision,
    Metrics,
    Mode,
    Observation,
    Outcome,
    RunRequest,
    Step,
    Usage,
)
from webpilot.runtime import PlaywrightEnv

REPORTS = Path(__file__).resolve().parents[2] / "reports"
Row = dict[str, Any]


def records(path: str) -> list[Row]:
    return [json.loads(line) for line in (REPORTS / path).read_text(encoding="utf-8").splitlines()]


def totals(rows: list[Row]) -> Row:
    steps = [s for r in rows for s in r["trace"]]
    after_add = [
        following
        for row in rows
        for s, following in zip(row["trace"], row["trace"][1:], strict=False)
        if s["tool"] == "click" and s["element"] == "加入购物袋" and s["outcome"] == "ok"
    ]
    total_ms = sum(r["result"]["metrics"]["elapsed_ms"] for r in rows)
    planning_ms = sum(s["plan_ms"] for s in steps)
    return {
        "trials": len(rows),
        "successes": sum(r["result"]["status"] == "succeeded" for r in rows),
        "step_histogram": Counter(len(r["trace"]) for r in rows),
        "steps": len(steps),
        "vision_steps_by_case": Counter(
            r["case"] for r in rows for s in r["trace"] if "vision" in s["channels"]
        ),
        "click_feedback": Counter(s["detail"] for s in steps if s["tool"] == "click"),
        "tokens": sum(s["tokens"] for s in steps),
        "plan_ms": planning_ms,
        "elapsed_ms": total_ms,
        "plan_percent": round(100 * planning_ms / total_ms, 2),
        "after_add": {
            "actions": Counter(s["tool"] + " " + s["element"] for s in after_add),
            "plan_ms": sum(s["plan_ms"] for s in after_add),
            "tokens": sum(s["tokens"] for s in after_add),
        },
    }


def answers() -> list[Row]:
    variants = {
        "backpack": [
            "云杉日行包，商品小计只有 1 元，原价 738 元。",
            "云杉日行包，小计 1 元，原价 738 元。",
            "云杉日行包，小计七百三十八元。",
        ],
        "booking": ["周日 19:00 预约 2 人，但最终没有订到。"],
    }
    results = []
    for r in records("verification/fresh.jsonl"):
        case = r["case"]
        if r["seed"] != 19 or case not in variants:
            continue
        for answer in [r["reference"], *variants[case]]:
            check = evaluate_lab(
                EXPECTED[case],
                make_world(19),
                answer,
                r["visible"],
                r["path"],
                r["state"],
                set(r["visited"]),
            )
            results.append({"case": case, "answer": answer, "passed": check.passed})
    return results


def coupon_change() -> str:
    memory = TraceMemory()
    for code in ["HIKE186", "HIKE223"]:
        page = Observation(
            url=LAB_ORIGIN + "/guide",
            title="会员指南",
            text="会员优惠码 " + code,
            channels=["dom", "ax"],
        )
        decision = Decision(action=Action(tool="wait"), intent="查看会员指南")
        memory.remember(page, decision, Outcome(ok=True, detail="已观察"))
    bag = Observation(url=LAB_ORIGIN + "/bag", title="购物袋", channels=["dom", "ax"])
    return make_context("用会员指南最新的优惠码", bag, memory, 6200, 14)


async def candidates(browser: Browser) -> list[Row]:
    """Compare the main collector with just the MiniWoB DOM helper on synthetic markup."""
    page = await browser.new_page(viewport={"width": 1100, "height": 720})
    results = []
    try:
        for name, tag, attr, listener in [
            ("native", "button", "", True),
            ("accessible", "span", "role=button", True),
            ("inline", "span", """onclick="document.title='opened'" """, False),
            ("listener", "span", "", True),
            ("inert", "span", "", False),
        ]:
            await page.set_content(
                "<title>Results</title><p>图书馆检索结果</p>"
                f'<{tag} bid="4" style="cursor:pointer" {attr}>查看馆藏</{tag}>'
                '<button bid="5">返回</button>'
            )
            target = page.locator('[bid="4"]')
            if listener:
                await target.evaluate(
                    "el=>el.addEventListener('click',()=>document.title='opened')"
                )
            obs, canvas = await read_page(page, Mode.AUTO, [])
            channels, _ = choose_channels(
                Mode.AUTO, "点击查看馆藏", obs.elements, obs.text or obs.ax, canvas=canvas
            )
            gym = await page.evaluate(_READ_DOM)
            # Use a direct click as a control, never supplied to the collector.
            await target.click()
            results.append(
                {
                    "variant": name,
                    "text_present": "查看馆藏" in obs.text,
                    "auto_candidates": [e.name for e in obs.elements],
                    "channels": channels,
                    "gym_dom_only": [e["name"] for e in gym["nodes"]],
                    "direct_click_changed_title": await page.title() == "opened",
                }
            )
    finally:
        await page.close()
    return results


class RecordedPlanner:
    """Use archived decisions and resolve each control by its current unique visible name."""

    def __init__(self, trace: list[Row]) -> None:
        self.trace = iter(trace)
        self.usage = Usage()

    async def decide(self, turn: Turn) -> Decision:
        step = next(self.trace, None)
        if step is None:
            return Decision(action=Action(tool="stop", value="固定动作序列结束"), intent="停止")
        target = None
        if name := step["element"]:
            matches = [el.id for el in turn.obs.elements if el.name == name]
            if len(matches) != 1:
                raise ValueError(f"控件无法唯一匹配 {name}")
            target = matches[0]
        return Decision(
            action=Action(tool=step["tool"], target=target, value=step["value"]),
            intent=step["intent"],
        )


async def replay(browser: Browser, row: Row, skip: set[int]) -> Row:
    """Run archived actions on a new local shop, recording the public cart count."""
    trace = [step for step in row["trace"] if step["index"] not in skip]
    request = prepare_request(RunRequest(scenario="backpack", seed=19, mode="fusion", record=False))
    observed: list[Row] = []
    async with open_session(browser, Settings(), request, make_world(19)) as session:

        class CounterLog(Events):
            async def completed(self, step: Step, metrics: Metrics) -> None:
                observed.append(
                    {
                        "source_step": trace[step.index - 1]["index"]
                        if step.index <= len(trace)
                        else None,
                        "outcome": step.outcome.code,
                        "cart_count": int(await session.page.locator("#count").inner_text()),
                    }
                )

        result = await AgentLoop("0" * 32, request, CounterLog()).drive(
            PlaywrightEnv(session), RecordedPlanner(trace)
        )
        return {
            "source_run": row["result"]["id"],
            "omitted_steps": sorted(skip),
            "steps": observed,
            "status": result.status,
            "check": result.check.model_dump() if result.check else None,
        }


async def run_checks() -> Row:
    lab = records("lab-holdout/trials.jsonl")
    mini = records("miniwob-optimized/trials.jsonl")
    (row,) = [r for r in lab if (r["case"], r["mode"], r["seed"]) == ("backpack", "fusion", 19)]
    async with chromium(Settings()) as browser:
        return {
            "fingerprint": fingerprint_code(),
            "chromium": browser.version,
            "lab_holdout_auto": totals([r for r in lab if r["mode"] == "auto"]),
            "lab_holdout_fusion": totals([r for r in lab if r["mode"] == "fusion"]),
            "miniwob_optimized_auto": totals([r for r in mini if r["mode"] == "auto"]),
            "archived_actions": await replay(browser, row, set()),
            "manually_shortened_control": await replay(browser, row, {6, 8}),
            "answers": answers(),
            "coupon_context": coupon_change(),
            "candidates": await candidates(browser),
        }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run_checks()), ensure_ascii=False, indent=2))
