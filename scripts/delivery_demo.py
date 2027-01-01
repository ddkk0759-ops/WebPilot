"""Capture a state-only order lookup with a local model and a verified local final answer."""

from __future__ import annotations

import argparse
import asyncio
import tempfile
from pathlib import Path

from reproduce import V5_RECEIPT

from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.lab.world import make_world
from webpilot.models import Policy, RunRequest, Status, Usage
from webpilot.runtime import run
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import export, offline_html
from webpilot.web.trace import read_trace

MODEL = "qwen3-vl-4b"
REQUEST = RunRequest(
    goal="只查订单 QY-1042 的物流状态，别显示取件码。",
    policy=Policy.MODEL,
    finish_from_receipt=True,
    seed=42,
)


async def capture(directory: Path, port: int) -> bytes:
    if not 1 <= port <= 65535 or fingerprint_code() != V5_RECEIPT:
        raise ValueError("请使用回执实验的归档代码和有效的本机模型端口")
    settings = Settings(
        data_dir=directory,
        model=ModelConfig(base_url=f"http://127.0.0.1:{port}/v1", model=MODEL),
    )
    store = Journal(directory)
    uid = store.create(REQUEST, model=settings.model).id
    store.transition(uid, Status.RUNNING)
    result = await run(REQUEST, settings=settings, run_id=uid, events=Recorder(store, uid))
    store.finish(result)
    if result.status != Status.SUCCEEDED:
        raise ValueError(result.reason)
    return export(store, uid, "zip")


def page(source: Path) -> bytes:
    """Reconstruct only a trace in which the model never received pickup details."""
    view, steps = read_trace(source)
    result = view.result
    check = result.check if result else None
    audit = check.assessment if check else None
    if (
        view.status != Status.SUCCEEDED
        or view.request != REQUEST
        or not steps
        or not view.profile
        or not view.profile.local
        or view.profile.model != MODEL
        or not result
        or result.answer != "QY-1042 物流状态 派送中。"
        or not check
        or not check.independent
        or not check.passed
        or check.evidence != ["QY-1042", "派送中"]
        or not audit
        or audit.commits
        or audit.repeated
        or audit.violations
        or any(s.outcome.effect or not s.observation.preview for s in steps)
        or view.metrics.receipt_answers != 1
        or not view.metrics.usage.calls
        or view.metrics.usage.estimated
        or not steps[-1].decision
        or not steps[-1].decision.receipt_answer
        or steps[-1].usage != Usage()
    ):
        raise ValueError("未能复核单笔查状态、页面来源和本机作答记录")
    world = make_world(REQUEST.seed)
    excluded = [o.number for o in world.orders if o.number != "QY-1042"]
    excluded.extend(o.pickup for o in world.orders)
    excluded.extend(o.date for o in world.orders)
    for step in steps:
        obs = step.observation
        if (
            "取件码" in obs.text + obs.ax
            or "预计送达" in obs.text + obs.ax
            or any(value in step.model_dump_json() for value in excluded)
        ):
            raise ValueError("轨迹中有查询范围外的物流信息")
    return offline_html(view, steps)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8181)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("请指定一个新的目录")
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        raw = asyncio.run(capture(root, args.port))
        source = root / "status-v5.zip"
        source.write_bytes(raw)
        html = page(source)
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "status-v5.zip").write_bytes(raw)
    (args.out / "status-v5.html").write_bytes(html)
    print("已核对只查物流状态的真实本机模型回放。")


if __name__ == "__main__":
    main()
