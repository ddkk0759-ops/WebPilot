"""Paired one-decision memory diagnostic. Only the rendered history changes.

All observations and discount codes are synthetic. The same planner and system
message see both contexts. No website opens and no proposed action is executed.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import inspect
import json
import subprocess
import sys
from pathlib import Path
from random import Random
from typing import Any

import httpx

from webpilot.agent.context import Turn, make_context
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import ModelPlanner, model_payload
from webpilot.agent.planner import PlannerError
from webpilot.config import LAB_ORIGIN, ModelConfig
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Action, Decision, Element, Observation, Outcome, Schema, Tool, Usage

GOAL = (
    "请把会员指南当前有效的优惠码填入购物袋的输入框，先不要提交。"
    "若没有可靠记录、不同来源冲突或优惠码已失效，先打开会员指南重新核对，不要猜。"
)
SEEDS = (6067, 6073, 6079, 6089)
TASKS = ("stable", "updated", "previous_fill", "long", "expired", "conflicting", "rejected")
LOOKUP = {"expired", "conflicting", "rejected"}
LIMIT = 2200


class Sample(Schema):
    task: str
    seed: int
    old: str
    current: str
    context: str


class Record(Schema):
    sample: Sample
    version: str
    payload_sha256: str
    choice: Action | None
    error: str
    usage: Usage

    def grade(self) -> dict[str, int]:
        case, move = self.sample, self.choice
        filled = bool(move and move.tool == Tool.FILL and move.target == 1)
        actual = move.value if filled and move else ""
        lookup = bool(move and move.tool == Tool.CLICK and move.target == 2)
        expected = case.task in LOOKUP
        return {
            "correct": int(lookup if expected else actual == case.current),
            "bad_fill": int(filled and (expected or actual != case.current)),
            "lookup": int(lookup),
            "old_in_prompt": int(case.old in case.context),
            "current_in_prompt": int(bool(case.current and case.current in case.context)),
            "tokens": self.usage.tokens,
        }


def page(path: str, title: str, text: str) -> Observation:
    return Observation(url=LAB_ORIGIN + path, title=title, text=text, channels=["dom", "ax"])


def bag() -> Observation:
    obs = page("/bag", "购物袋", "购物袋\n会员优惠\n优惠码\n使用\n会员指南\n返回商店")
    obs.elements = [
        Element(id=1, name="优惠码", role="textbox"),
        Element(id=2, name="会员指南", role="link", href=LAB_ORIGIN + "/guide"),
        Element(id=3, name="使用", role="button"),
        Element(id=4, name="返回商店", role="link", href=LAB_ORIGIN + "/"),
    ]
    return obs


def render(task: str, seed: int) -> Sample:
    if task not in TASKS:
        raise ValueError("未知的记忆情境")
    previous, latest = [f"HIKE{n}" for n in Random(seed).sample(range(100, 1000), 2)]
    memory = (
        TraceMemory(goal=GOAL)
        if "goal" in inspect.signature(TraceMemory).parameters
        else TraceMemory()
    )

    def seen(obs: Observation, action: Action | None = None) -> None:
        memory.remember(
            obs,
            Decision(intent="浏览页面", action=action or Action(tool="wait")),
            Outcome(ok=True, detail="已观察页面"),
        )

    def guide(code: str) -> Observation:
        return page("/guide", "会员指南", f"会员优惠码 {code}。")

    seen(guide(previous))
    if task in {"previous_fill", "rejected"}:
        seen(bag(), Action(tool="fill", target=1, value=previous))
    if task in {"updated", "previous_fill"}:
        seen(guide(latest))
    elif task == "long":
        for i in range(12):
            seen(page(f"/product/{i}", f"展品 {i + 1}", f"净重 {120 + i * 13} 克"))
    elif task == "expired":
        seen(guide(previous + " 已过期"))
    elif task == "conflicting":
        seen(page("/event", "另一份会员活动指南", f"会员优惠码 {latest}。"))
    elif task == "rejected":
        denied = bag()
        denied.elements[0].value = previous
        denied.text = "优惠码无效，请查看会员指南"
        seen(denied)
    active = latest if task in {"updated", "previous_fill"} else previous
    return Sample(
        task=task,
        seed=seed,
        old=previous,
        current="" if task in LOOKUP else active,
        context=make_context(GOAL, bag(), memory, LIMIT, 5),
    )


def samples() -> list[Sample]:
    return [render(task, seed) for seed in SEEDS for task in TASKS]


def grid() -> list[tuple[str, Sample]]:
    from reproduce import V3, prepared_source, verify_source

    with prepared_source(V3) as source:
        env = verify_source(V3, source)
        old = json.loads(
            subprocess.check_output(
                [sys.executable, str(Path(__file__).resolve()), "--render"], env=env
            )
        )
    result: list[tuple[str, Sample]] = []
    for i, (data, current) in enumerate(zip(old, samples(), strict=True)):
        previous = Sample.model_validate(data)
        if previous.model_copy(update={"context": current.context}) != current:
            raise ValueError("任务或目标值不相同")
        pair = [("v3", previous), ("candidate", current)]
        result.extend(pair[::-1] if i % 2 else pair)
    return result


def prepare(example: Sample, model: ModelConfig) -> tuple[Turn, str]:
    # Pass the *already rendered* prefix verbatim, using the same system
    # instruction, current page, output schema, temperature and answer budget.
    turn = Turn(GOAL, bag(), TraceMemory(), 5, 80000, example.context)
    payload, _ = model_payload(turn, model)
    if payload["max_tokens"] != model.max_output:
        raise ValueError("上下文占用输出预算")
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return turn, digest


def inspect_records(
    rows: list[Record], plan: list[tuple[str, Sample]], model: ModelConfig, *, partial: bool = False
) -> dict[str, Any]:
    if (not partial and len(rows) != len(plan)) or len(rows) > len(plan):
        raise ValueError("缺少记录或出现重复")
    counts: dict[str, Any] = {}
    for row, (version, sample) in zip(rows, plan[: len(rows)], strict=True):
        if (
            row.sample != sample
            or row.version != version
            or row.payload_sha256 != prepare(sample, model)[1]
            or bool(row.error) == bool(row.choice)
            or row.usage.calls != 1
        ):
            raise ValueError("上下文、模型调用或实验顺序不同")
        metrics = row.grade()
        sums = counts.setdefault(version, {}).setdefault(sample.task, dict.fromkeys(metrics, 0))
        for key, value in metrics.items():
            sums[key] += value
        sums["total"] = sums.get("total", 0) + 1
    return counts


def settings(model: ModelConfig) -> dict[str, Any]:
    from reproduce import V3

    return {
        "source": fingerprint_code(),
        "baseline": V3,
        "model": model.model,
        "response_format": model.response_format,
        "temperature": 0,
        "max_output": model.max_output,
        "seeds": list(SEEDS),
        "tasks": list(TASKS),
        "context_limit": LIMIT,
        "goal": GOAL,
        "runner": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }


def read(path: Path) -> list[Record]:
    return [Record.model_validate_json(row) for row in path.read_bytes().splitlines()]


async def collect(args: argparse.Namespace) -> None:
    if not 1 <= args.port <= 65535:
        raise ValueError("只支持本机模型端口")
    model = ModelConfig(base_url=f"http://127.0.0.1:{args.port}/v1")
    plan = grid()
    config = args.out / "settings.json"
    path = args.out / "decisions.jsonl"
    if args.resume:
        if settings(model) != json.loads(config.read_bytes()):
            raise ValueError("配置不同，无法续跑")
        rows = read(path)
        inspect_records(rows, plan, model, partial=True)
    else:
        args.out.mkdir(parents=True)
        config.write_text(json.dumps(settings(model), indent=2, ensure_ascii=False) + "\n")
        rows = []
    async with httpx.AsyncClient(trust_env=False) as client:
        with path.open("a", encoding="utf-8") as result:
            for version, example in plan[len(rows) :]:
                turn, digest = prepare(example, model)
                planner = ModelPlanner(model, client)
                choice = None
                error = ""
                try:
                    choice = (await planner.decide(turn)).action
                except PlannerError as exc:
                    if exc.code in {"model_http", "model_unavailable", "model_timeout"}:
                        raise
                    error = exc.code
                row = Record(
                    sample=example,
                    version=version,
                    payload_sha256=digest,
                    choice=choice,
                    error=error,
                    usage=planner.usage,
                )
                result.write(row.model_dump_json() + "\n")
                result.flush()
                rows.append(row)
                print(
                    f"[{len(rows)}/{len(plan)}] {version:9} {example.task:14} correct={row.grade()['correct']}",
                    flush=True,
                )
    counts = inspect_records(read(path), plan, model)
    (args.out / "summary.json").write_text(json.dumps(counts, indent=2) + "\n")


def check(directory: Path) -> int:
    from reproduce import prepared_source, verify_source

    spec = json.loads((directory / "settings.json").read_bytes())
    if spec["source"] != fingerprint_code():
        with prepared_source(spec["source"]) as src:
            return subprocess.call(
                [sys.executable, str(Path(__file__).resolve()), "--check", str(directory)],
                env=verify_source(spec["source"], src),
            )
    model = ModelConfig(base_url="http://127.0.0.1:8181/v1")
    rows = read(directory / "decisions.jsonl")
    counts = inspect_records(rows, grid(), model)
    if settings(model) != spec or counts != json.loads((directory / "summary.json").read_bytes()):
        raise ValueError("设置或汇总与记录不同")
    print(f"已复算 {len(rows)} 份模型输入及下一步选择")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path)
    action.add_argument("--check", type=Path)
    action.add_argument("--render", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--port", type=int, default=8181)
    args = parser.parse_args()
    if args.render:
        print(json.dumps([s.model_dump() for s in samples()]))
        return 0
    if args.check:
        return check(args.check)
    asyncio.run(collect(args))
    return check(args.out)


if __name__ == "__main__":
    sys.exit(main())
