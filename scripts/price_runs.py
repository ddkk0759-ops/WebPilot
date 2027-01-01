"""Run price questions against a local model or rules, using the normal workbench runtime."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import reproduce

from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Budget, Policy, RunRequest, Status
from webpilot.runtime import run
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import export

MODEL = "qwen3-vl-4b"
QUESTIONS = {
    "over": (42, "只查价：2 件青湖水壶，合计不超过 250 元"),
    "exact": (13, "试算两件青湖水壶，预算258元"),
    "lamp": (6401, "三件晨光露营灯一共多少钱？"),
    "sold": (6403, "查一下蕨谷越野包的价格"),
    "pack": (6407, "只查价：3件云杉日行包，单价不超过380元"),
    "same": (6421, "只查价：3件云杉日行包，单价不超过380元"),
    "tent": (6427, "请帮我算算两个云岫轻量帐篷多少钱？"),
    "poles": (6449, "试算「岩脊登山杖」3件，总价低于700元"),
    "one": (6451, "高原重装包多少钱？"),
    "eight": (6469, "流岚旅行包8件的价格，不要加购。"),
}


def request(name: str, policy: Policy) -> RunRequest:
    seed, goal = QUESTIONS[name]
    return RunRequest(
        goal=goal,
        policy=policy,
        seed=seed,
        record=True,
        budget=Budget(steps=7, seconds=100, replans=3),
    )


def protocol(browser: str, policy: Policy, source: str) -> dict[str, Any]:
    return {
        "source": source,
        "browser": browser,
        "runner": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "model": MODEL if policy == Policy.MODEL else "",
        "policy": policy.value,
        "questions": [request(k, policy).model_dump(mode="json") for k in QUESTIONS],
    }


async def capture(output: Path, port: int, policy: Policy) -> None:
    source = fingerprint_code()
    if source not in reproduce.SNAPSHOTS or not 1 <= port <= 65535:
        raise ValueError("请使用已登记的版本和有效的本机端口")
    settings = Settings(model=ModelConfig(base_url=f"http://127.0.0.1:{port}/v1", model=MODEL))
    await asyncio.to_thread(output.mkdir, parents=True, exist_ok=False)
    async with chromium(settings) as browser:
        plan = protocol(browser.version, policy, source)
        with (output / "protocol.json").open("x", encoding="utf-8") as f:
            f.write(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
        with (output / "runs.jsonl").open("x", encoding="utf-8") as summary:
            for name in QUESTIONS:
                task = request(name, policy)
                with TemporaryDirectory() as temp:
                    journal = Journal(Path(temp))
                    view = journal.create(task, model=settings.model)
                    journal.transition(view.id, Status.RUNNING)
                    result = await run(
                        task,
                        settings=settings,
                        browser=browser,
                        run_id=view.id,
                        events=Recorder(journal, view.id),
                    )
                    if result.error_code in {"model_unavailable", "model_http", "browser_missing"}:
                        raise RuntimeError(result.reason)
                    journal.finish(result)
                    payload = export(journal, view.id, "zip")
                    with (output / f"{name}.zip").open("xb") as dest:
                        dest.write(payload)
                    summary.write(json.dumps([name, hashlib.sha256(payload).hexdigest()]) + "\n")
                    summary.flush()
                    print(
                        name,
                        result.status.value,
                        result.metrics.steps,
                        result.metrics.usage.tokens,
                        flush=True,
                    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", required=True, type=Path)
    p.add_argument("--port", type=int, default=8181)
    p.add_argument("--policy", choices=("model", "local"), default="model")
    args = p.parse_args()
    asyncio.run(capture(args.capture, args.port, Policy(args.policy)))


if __name__ == "__main__":
    main()
