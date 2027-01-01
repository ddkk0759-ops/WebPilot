"""Show why a new simulated booking slot requires its own decision.

This fixture uses a scripted operator and a private, temporary simulation.
It never reads a user's journal or makes requests to an external service.
"""

from __future__ import annotations

import argparse
import asyncio
import tempfile
import zipfile
from pathlib import Path

from webpilot.config import Settings
from webpilot.lab.intent import prepare_request
from webpilot.models import Policy, RunRequest, Status, Tool
from webpilot.service import Approval, Manager
from webpilot.web.replay import offline_html, zip_trace
from webpilot.web.trace import read_trace

REQUEST = RunRequest(
    scenario="booking", seed=42, policy=Policy.LOCAL, confirm_writes=True, record=True
)
PROMPTS = {
    5: "预约山野观星，周六 19:00，共 2 人。",
    7: "预约山野观星，周日 19:00，共 2 人。",
}


async def capture(state: Path) -> bytes:
    manager = Manager(Settings(data_dir=state))
    approved: dict[int, str] = {}
    try:
        uid = manager.submit(REQUEST).id
        async with asyncio.timeout(60), manager.watch(uid) as notice:
            while True:
                notice.clear()
                live = manager.live(uid)
                if live.run.status.terminal:
                    break
                if live.run.status == Status.PAUSED:
                    pending = live.pending
                    if (
                        not pending
                        or not pending.write
                        or pending.write.phase != "approval"
                        or pending.write.operation != "reserve"
                        or pending.write.summary != PROMPTS.get(pending.index)
                        or pending.index in approved
                        or pending.write.ticket in approved.values()
                    ):
                        raise ValueError("不是预期的预约确认，未继续")
                    approved[pending.index] = pending.write.ticket
                    manager.approve(uid, Approval(index=pending.index, ticket=pending.write.ticket))
                await notice.wait()
        if list(approved) != list(PROMPTS):
            raise ValueError("没有依次核对两次场次")
        return zip_trace(*manager.journal.archive(uid))
    finally:
        await manager.close()


def page(source: Path) -> bytes:
    view, steps = read_trace(source)
    result = view.result
    check = result.check if result else None
    audit = check.assessment if check else None
    if (
        view.request != prepare_request(REQUEST)
        or view.status != Status.SUCCEEDED
        or not check
        or not check.independent
        or not check.passed
        or not audit
        or audit.commits != 1
        or audit.repeated
        or audit.violations
        or view.metrics.usage.calls
        or not result
        or not result.answer
        or "周日" not in result.answer
        or [s.index for s in steps if s.outcome.effect] != list(PROMPTS)
    ):
        raise ValueError("示例与两次确认、一次成功预约的记录不一致")
    for index, prompt in PROMPTS.items():
        step = steps[index - 1]
        effect = step.outcome.effect
        first = index == 5
        if (
            not effect
            or effect.approval != prompt
            or effect.operation != "reserve"
            or not step.decision
            or step.decision.action.tool != Tool.CLICK
            or effect.status != ("rejected" if first else "confirmed")
            or ("周六" if first else "周日") not in effect.before
            or ("满员" if first else "周日") not in effect.after
        ):
            raise ValueError(f"第 {index} 步确认与回执不匹配")
    with zipfile.ZipFile(source) as bundle:
        if b'"ticket"' in bundle.read("trace.jsonl") + bundle.read("run.json"):
            raise ValueError("回放不应携带实时确认编号")
    return offline_html(view, steps)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    folder = parser.parse_args().out
    folder.mkdir(parents=True, exist_ok=False)
    source = folder / "confirm-v5.zip"
    with tempfile.TemporaryDirectory() as state:
        payload = asyncio.run(capture(Path(state)))
    with source.open("xb") as target:
        target.write(payload)
    with source.with_suffix(".html").open("xb") as html:
        html.write(page(source))
    print("模拟操作员分别确认了两次预约，商城只有一次成功提交", source)


if __name__ == "__main__":
    main()
