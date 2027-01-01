"""Refresh labeled preview frames from verified local runs (no model calls)."""

import argparse
import asyncio
import json
from pathlib import Path

from webpilot.agent.loop import Events
from webpilot.browser.session import chromium
from webpilot.config import Settings
from webpilot.eval.gym import run_gym
from webpilot.eval.miniwob import BENCH_TASKS
from webpilot.models import Metrics, RunRequest, Status, Step
from webpilot.runtime import run

ROOT = Path(__file__).resolve().parents[1] / "src/webpilot/web/static/previews"
FRAMES = {
    "backpack": 1,
    "color": 2,
    "tracking": 4,
    "coupon": 2,
    "booking": 6,
    "compare": 2,
    "lantern": 2,
    "blue": 3,
}


class Preview(Events):
    def __init__(self, case: str) -> None:
        self.case = case
        self.image: bytes | None = None
        self.url: str = ""

    async def completed(self, step: Step, metrics: Metrics) -> None:
        if step.index == FRAMES.get(self.case, 1):
            self.image = step.observation.preview
            self.url = step.observation.url


async def lab_samples() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    config = Settings()
    pages: dict[str, str] = {}
    async with chromium(config) as browser:
        for case in FRAMES:
            capture = Preview(case)
            result = await run(
                RunRequest(scenario=case, seed=42),
                browser=browser,
                events=capture,
                settings=config,
            )
            if not capture.image or result.status != Status.SUCCEEDED:
                raise RuntimeError(f"Failed to capture {case}: {result.reason}")
            (ROOT / f"{case}.jpg").write_bytes(capture.image)
            pages[case] = capture.url
            print(case, len(capture.image), "bytes")
    (ROOT / "pages.json").write_text(json.dumps(pages, indent=2, ensure_ascii=False) + "\n")


async def gym_samples() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    pages = {}
    for task in BENCH_TASKS:
        capture = Preview(task)
        result = await run_gym(task, seed=42, settings=Settings(), record=True, events=capture)
        if not capture.image or result.status != Status.SUCCEEDED:
            raise RuntimeError(f"Failed to capture {task}: {result.reason}")
        pages[task] = result.goal
        (ROOT / f"miniwob-{task}.jpg").write_bytes(capture.image)
        print(task, result.goal, flush=True)
    (ROOT / "miniwob.json").write_text(
        json.dumps(pages, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gym", action="store_true", help="仅刷新 MiniWoB++ 示例图和目标")
    args = parser.parse_args()
    asyncio.run(gym_samples() if args.gym else lab_samples())
