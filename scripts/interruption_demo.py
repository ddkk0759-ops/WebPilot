"""Record a lab session closed after the site changed but before the click returned."""

from __future__ import annotations

import argparse
import asyncio
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from playwright.async_api import Locator

from webpilot.config import Settings
from webpilot.models import Policy, RunRequest, Status, Tool
from webpilot.service import Manager
from webpilot.web.replay import offline_html, zip_trace
from webpilot.web.trace import read_trace

SEED = 8837


async def capture(state: Path) -> bytes:
    manager = Manager(Settings(data_dir=state))
    original = Locator.click
    changed = asyncio.Event()
    observed: list[int] = []

    async def interrupt(locator: Locator, **options: Any) -> None:
        target = not options.get("trial") and await locator.get_attribute("id") == "add"
        await original(locator, **options)
        if target:
            # Independent fault trigger only. The agent never receives this reading.
            observed.append(await locator.page.evaluate("JSON.parse(localStorage.bag)[0].qty"))
            changed.set()
            await asyncio.Future[None]()

    with patch.object(Locator, "click", interrupt):
        try:
            job = manager.submit(RunRequest(scenario="lantern", policy=Policy.LOCAL, seed=SEED))
            await asyncio.wait_for(changed.wait(), timeout=35)
        finally:
            await manager.close()
    if observed != [1]:
        raise ValueError("未观察到预期的一次模拟加购")
    return zip_trace(*manager.journal.archive(job.id))


def page(source: Path) -> bytes:
    view, steps = read_trace(source)
    review = view.result.write_review if view.result else None
    if (
        not review
        or not review.recorded
        or review.operation != "bag_add"
        or review.index != len(steps)
        or view.status != Status.CANCELLED
        or view.request.scenario != "lantern"
        or view.request.policy != Policy.LOCAL
        or view.request.seed != SEED
        or view.metrics.usage.calls
        or not steps[-1].decision
        or steps[-1].decision.action.tool != Tool.CLICK
        or steps[-1].outcome.code != "write_unknown"
        or not steps[-1].outcome.effect
        or steps[-1].outcome.effect.interruption != "task_ended"
        or any(s.outcome.effect for s in steps[:-1])
    ):
        raise ValueError("中断回放与本地规则关停示例不一致")
    return offline_html(view, steps)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="新建的输出目录")
    folder = parser.parse_args().out
    folder.mkdir(parents=True, exist_ok=False)
    source = folder / "interrupted-v4.zip"
    with tempfile.TemporaryDirectory() as state:
        data = asyncio.run(capture(Path(state)))
    with source.open("xb") as output:
        output.write(data)
    with source.with_suffix(".html").open("xb") as html:
        html.write(page(source))
    print("已核对模拟商城中的数量和中断记录", source)


if __name__ == "__main__":
    main()
