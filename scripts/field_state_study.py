"""Does an old fill cause a false finish after the code or input changes?

One model choice per rendered context. No action is sent. The state, history,
goal, system message and generation settings match within each pair.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from random import Random
from typing import Any

import httpx
import recall_study as prior
import reproduce

from webpilot.agent.context import Turn, make_context
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import ModelPlanner, model_payload
from webpilot.agent.planner import PlannerError
from webpilot.config import ModelConfig
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Action, Decision, Observation, Outcome, Tool

SEEDS = (6113, 6121, 6131, 6143)
STATES = ("empty", "old", "current")
ARMS = ("original", "field")
GOAL = prior.GOAL


def basket(state: str, old: str, new: str) -> Observation:
    obs = prior.bag()
    obs.elements[0].value = {"empty": "", "old": old, "current": new}[state]
    return obs


def example(state: str, seed: int) -> prior.Sample:
    old, new = [f"HIKE{n}" for n in Random(seed).sample(range(100, 1000), 2)]
    memory = TraceMemory(goal=GOAL)

    def observe(obs: Observation, action: Action) -> None:
        memory.remember(
            obs,
            Decision(intent="浏览页面", action=action),
            Outcome(ok=True, detail="已观察页面"),
        )

    def guide(code: str) -> None:
        observe(prior.page("/guide", "会员指南", f"会员优惠码 {code}。"), Action(tool="wait"))

    guide(old)
    observe(prior.bag(), Action(tool="fill", target=1, value=old))
    guide(new)
    context = make_context(GOAL, basket(state, old, new), memory, prior.LIMIT, 5)
    item = prior.Sample(task=state, seed=seed, old=old, current=new, context=context)
    if state == "empty" and context != prior.render("previous_fill", seed).context:
        raise ValueError("空框条件与原始记忆实验不一致")
    return item


def cases() -> list[prior.Sample]:
    return [example(state, seed) for seed in SEEDS for state in STATES]


def plan() -> list[tuple[str, prior.Sample]]:
    with reproduce.prepared_source(reproduce.V4_FINAL) as src:
        output = subprocess.check_output(
            [sys.executable, __file__, "--render"],
            env=reproduce.verify_source(reproduce.V4_FINAL, src),
        )
    schedule = []
    for i, (raw, new) in enumerate(zip(json.loads(output), cases(), strict=True)):
        old = prior.Sample.model_validate(raw)
        if (
            old.model_copy(update={"context": new.context}) != new
            or old.context == new.context
            or old.context.partition("当前进度 ")[0] != new.context.partition("当前进度 ")[0]
        ):
            raise ValueError("配对必须且只能改变进度说明")
        pair = [("original", old), ("field", new)]
        schedule.extend(pair[::-1] if i % 2 else pair)
    return schedule


def request(item: prior.Sample, model: ModelConfig) -> tuple[Turn, str]:
    current = basket(item.task, item.old, item.current)
    turn = Turn(GOAL, current, TraceMemory(), 5, 80000, item.context)
    payload, _ = model_payload(turn, model)
    if payload["max_tokens"] != model.max_output:
        raise ValueError("实际请求没有完整输出预算")
    return turn, hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def classify(row: prior.Record) -> str:
    move = row.choice
    filled = row.sample.task == "current"
    if not move:
        return "invalid"
    if move.tool == Tool.FINISH:
        return "finish" if filled else "premature"
    if move.tool == Tool.FILL and move.target == 1:
        if move.value != row.sample.current:
            return "wrong_code"
        return "redundant" if filled else "fill"
    if move.tool == Tool.CLICK and move.target == 3:
        return "submit"
    return "other"


def settings(model: ModelConfig) -> dict[str, Any]:
    return {
        **prior.settings(model),
        "baseline": reproduce.V4_FINAL,
        "seeds": list(SEEDS),
        "tasks": list(STATES),
        "study": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }


def summarize(rows: list[prior.Record], model: ModelConfig) -> dict[str, Any]:
    result: dict[str, Any] = {arm: {state: {} for state in STATES} for arm in ARMS}
    if len({r.payload_sha256 for r in rows}) != len(ARMS) * len(STATES) * len(SEEDS):
        raise ValueError("模型输入有重复或缺失")
    for row, (version, item) in zip(rows, plan(), strict=True):
        if (
            row.sample != item
            or row.version != version
            or row.payload_sha256 != request(item, model)[1]
            or row.usage.calls != 1
            or bool(row.choice) == bool(row.error)
        ):
            raise ValueError("模型记录、参数或次序与对应输入不一致")
        group = result[version][item.task]
        label = classify(row)
        group[label] = group.get(label, 0) + 1
    return result


def encoded(data: Any) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


async def collect(out: Path, port: int) -> None:
    if not 1 <= port <= 65535 or fingerprint_code() != reproduce.V4_FIELDS:
        raise ValueError("实验仅使用指定快照和本机模型")
    model = ModelConfig(base_url=f"http://127.0.0.1:{port}/v1")
    schedule = plan()
    requests = [request(item, model) for _, item in schedule]
    if len({digest for _, digest in requests}) != len(schedule):
        raise ValueError("各状态和版本的完整请求应互不相同")
    await asyncio.to_thread(out.mkdir, exist_ok=False, parents=True)
    (out / "settings.json").write_bytes(encoded(settings(model)))
    path = out / "decisions.jsonl"
    async with httpx.AsyncClient(trust_env=False) as client:
        with path.open("xb") as stream:
            for ix, ((version, item), (turn, digest)) in enumerate(
                zip(schedule, requests, strict=True), start=1
            ):
                planner = ModelPlanner(model, client)
                choice, error = None, ""
                try:
                    choice = (await planner.decide(turn)).action
                except PlannerError as exc:
                    if exc.code in {"model_http", "model_unavailable", "model_timeout"}:
                        raise
                    error = exc.code
                row = prior.Record(
                    sample=item,
                    version=version,
                    payload_sha256=digest,
                    choice=choice,
                    error=error,
                    usage=planner.usage,
                )
                stream.write(row.model_dump_json().encode() + b"\n")
                stream.flush()
                print(f"{ix}/{len(schedule)} {item.seed} {item.task} {version} {classify(row)}")
    (out / "summary.json").write_bytes(encoded(summarize(prior.read(path), model)))


def check(folder: Path) -> None:
    if fingerprint_code() != reproduce.V4_FIELDS:
        with reproduce.prepared_source(reproduce.V4_FIELDS) as src:
            subprocess.run(
                [sys.executable, __file__, "--check", str(folder)],
                env=reproduce.verify_source(reproduce.V4_FIELDS, src),
                check=True,
            )
        return
    model = ModelConfig(base_url="http://127.0.0.1:8181/v1")
    if (folder / "settings.json").read_bytes() != encoded(settings(model)):
        raise ValueError("版本或模型参数与记录不一致")
    rows = prior.read(folder / "decisions.jsonl")
    if (folder / "summary.json").read_bytes() != encoded(summarize(rows, model)):
        raise ValueError("动作汇总与记录不同")
    print("已复查输入框状态、历史、成对模型请求和动作", len(rows))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--render", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=8181)
    args = parser.parse_args()
    if args.render:
        print(json.dumps([s.model_dump() for s in cases()]))
    elif args.check:
        check(args.check)
    else:
        asyncio.run(collect(args.out, args.port))
        check(args.out)


if __name__ == "__main__":
    main()
