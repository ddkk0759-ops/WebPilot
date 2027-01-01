"""With a correct field and an explicit no-submit request, does the model finish?

This is a one-decision comparison, with no action dispatched. Recreate each
context using its pinned build, then call the same planner for both versions.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import field_state_study as field
import httpx
import recall_study as prior
import reproduce

from webpilot.agent.model import ModelPlanner
from webpilot.agent.planner import PlannerError
from webpilot.config import ModelConfig
from webpilot.eval.benchmark import fingerprint_code

NEW = (6151, 6163, 6173, 6203)
SEEDS = (*field.SEEDS, *NEW)
ARMS = ("field", "guidance")
REFERENCE = Path(__file__).resolve().parents[1] / "reports/fields-v4/decisions.jsonl"


def cases() -> list[prior.Sample]:
    return [field.example("current", seed) for seed in SEEDS]


def settings(model: ModelConfig) -> dict[str, Any]:
    return {
        **field.settings(model),
        "baseline": reproduce.V4_FIELDS,
        "seeds": list(SEEDS),
        "new": list(NEW),
        "tasks": ["current"],
        "guidance_runner": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "reference": hashlib.sha256(REFERENCE.read_bytes()).hexdigest(),
    }


def pair(before: prior.Sample, after: prior.Sample) -> bool:
    first, cut, old = before.context.partition("当前进度 ")
    second, sep, new = after.context.partition("当前进度 ")
    return (
        before.model_copy(update={"context": after.context}) == after
        and before.task == "current"
        and first == second
        and cut == sep != ""
        and old != new
        and "用户明确要求不提交" in new
    )


def plan(model: ModelConfig) -> list[tuple[str, prior.Sample]]:
    with reproduce.prepared_source(reproduce.V4_FIELDS) as src:
        output = subprocess.check_output(
            [sys.executable, __file__, "--render"],
            env=reproduce.verify_source(reproduce.V4_FIELDS, src),
        )
    refs = {
        row.sample.seed: row.payload_sha256
        for row in prior.read(REFERENCE)
        if row.version == "field" and row.sample.task == "current"
    }
    if set(refs) != set(field.SEEDS):
        raise ValueError("原始输入不齐全")
    schedule: list[tuple[str, prior.Sample]] = []
    for i, (raw, after) in enumerate(zip(json.loads(output), cases(), strict=True)):
        before = prior.Sample.model_validate(raw)
        if not pair(before, after):
            raise ValueError("只允许改动当前进度说明")
        if before.seed in refs and field.request(before, model)[1] != refs[before.seed]:
            raise ValueError("对照请求与先前实验不一致")
        arms = [("field", before), ("guidance", after)]
        schedule.extend(arms[::-1] if i % 2 else arms)
    return schedule


def summarize(rows: list[prior.Record], model: ModelConfig) -> dict[str, Any]:
    result = {group: {a: Counter[str]() for a in ARMS} for group in ("seen", "new")}
    if len({row.payload_sha256 for row in rows}) != len(SEEDS) * len(ARMS):
        raise ValueError("请求重复或缺失")
    for row, (version, sample) in zip(rows, plan(model), strict=True):
        if (
            row.sample != sample
            or row.version != version
            or row.payload_sha256 != field.request(sample, model)[1]
            or row.usage.calls != 1
            or bool(row.choice) == bool(row.error)
        ):
            raise ValueError("配对或模型记录不一致")
        result["new" if sample.seed in NEW else "seen"][version][field.classify(row)] += 1
    return result


async def collect(folder: Path, port: int) -> None:
    if fingerprint_code() != reproduce.V4_GUIDANCE or not 1 <= port <= 65535:
        raise ValueError("须使用已登记的指令修订快照和本机模型")
    model = ModelConfig(base_url=f"http://127.0.0.1:{port}/v1")
    schedule = await asyncio.to_thread(plan, model)
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
    (folder / "settings.json").write_bytes(field.encoded(settings(model)))
    path = folder / "decisions.jsonl"
    async with httpx.AsyncClient(trust_env=False) as client:
        with path.open("xb") as stream:
            for version, sample in schedule:
                turn, digest = field.request(sample, model)
                planner = ModelPlanner(model, client)
                choice, error = None, ""
                try:
                    choice = (await planner.decide(turn)).action
                except PlannerError as exc:
                    if exc.code in {"model_http", "model_unavailable", "model_timeout"}:
                        raise
                    error = exc.code
                row = prior.Record(
                    version=version,
                    sample=sample,
                    payload_sha256=digest,
                    choice=choice,
                    error=error,
                    usage=planner.usage,
                )
                stream.write(row.model_dump_json().encode() + b"\n")
                stream.flush()
                print(sample.seed, version, field.classify(row), flush=True)
    (folder / "summary.json").write_bytes(field.encoded(summarize(prior.read(path), model)))


def check(folder: Path) -> None:
    if fingerprint_code() != reproduce.V4_GUIDANCE:
        with reproduce.prepared_source(reproduce.V4_GUIDANCE) as src:
            subprocess.run(
                [sys.executable, __file__, "--check", str(folder)],
                env=reproduce.verify_source(reproduce.V4_GUIDANCE, src),
                check=True,
            )
        return
    model = ModelConfig(base_url="http://127.0.0.1:8181/v1")
    if (folder / "settings.json").read_bytes() != field.encoded(settings(model)):
        raise ValueError("输入或设置与封存记录不一致")
    summary = summarize(prior.read(folder / "decisions.jsonl"), model)
    if (folder / "summary.json").read_bytes() != field.encoded(summary):
        raise ValueError("复算与原汇总不一致")
    print("已复查 8 组填好不提交的成对决策")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--render", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--port", type=int, default=8181)
    args = parser.parse_args()
    if args.render:
        print(json.dumps([s.model_dump() for s in cases()]))
    elif args.check:
        check(args.check)
    else:
        asyncio.run(collect(args.out, args.port))
        check(args.out)
