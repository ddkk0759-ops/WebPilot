"""Counterbalanced lab runs crossing response format and read-only navigation.

The model receives the same system instructions, action schema, observation
policy, budgets and verifier in all four conditions. Response format controls
how the server constrains decoding. Never relax the post-generation validator.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import io
import json
import math
import os
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Literal

from check_reliability import check_navigation

from webpilot.agent.model import SYSTEM, Move
from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code, metadata
from webpilot.eval.report import Experiment, Manifest, TraceCollector, Trial
from webpilot.lab.scenarios import SCENARIOS
from webpilot.models import Mode, Policy, RunRequest, Schema, Status
from webpilot.runtime import run

Arm = Literal["A", "B", "C", "D"]
ARMS: tuple[Arm, ...] = ("A", "B", "C", "D")
SEEDS = (1237, 1249, 1259, 1277)
# Fixed before capture. Include ranking, a product variant, and a
# read-only lookup for which the navigation shortcut cannot apply.
CASES = ("backpack", "color", "tracking")
# Each arm appears once at each position. Across four orders each directed
# pair (X followed by Y within a block) occurs once.
ORDER = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
CONTRASTS: tuple[tuple[Arm, Arm], ...] = (("A", "B"), ("C", "D"), ("A", "C"), ("B", "D"))
Score = dict[str, str | int | float]


def experiment(arm: Arm) -> Experiment:
    return Experiment(
        suite="lab",
        policy=Policy.MODEL,
        modes=(Mode.AUTO,),
        seeds=SEEDS,
        cases=CASES,
        reuse_navigation=arm in {"B", "D"},
    )


def response(arm: Arm) -> str:
    return "json_schema" if arm in {"C", "D"} else "json_object"


def settings(arm: Arm, port: int) -> Settings:
    return Settings(
        model=ModelConfig(base_url=f"http://127.0.0.1:{port}/v1", response_format=response(arm))
    )


class Cell(Schema):
    seed: int
    case: str
    arm: Arm
    position: int


def grid() -> list[Cell]:
    return [
        Cell(seed=seed, case=case, arm=ARMS[arm], position=pos)
        for i, seed in enumerate(SEEDS)
        for j, case in enumerate(CASES)
        for pos, arm in enumerate(ORDER[(i + j) % 4], 1)
    ]


def digest() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def prompt_digest() -> str:
    schema = json.dumps(Move.model_json_schema(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256((SYSTEM + "\n" + schema).encode()).hexdigest()


class Plan(Schema):
    source: str
    runner: str
    prompt: str
    arms: dict[Arm, Manifest]

    def verify(self) -> None:
        if (
            self.source != fingerprint_code()
            or self.runner != digest()
            or self.prompt != prompt_digest()
            or set(self.arms) != set(ARMS)
        ):
            raise ValueError("执行源码、脚本、指令或实验配置有变动")
        base = self.arms["A"].runtime
        for arm, record in self.arms.items():
            config = settings(arm, 8181).model
            if (
                record.experiment != experiment(arm)
                or record.fingerprint != self.source
                or base | {"response_format": response(arm)} != record.runtime
                or base.get("model") != config.model
                or base.get("temperature") != "0"
                or base.get("backend") != "local"
                or not base.get("chromium")
                or base.get("max_output") != str(config.max_output)
                or base.get("context_window") != str(config.window)
                or base.get("model_timeout") != str(config.timeout_s)
            ):
                raise ValueError("输入、模型、环境或预算不匹配")


class Point(Schema):
    cell: Cell
    trial: Trial

    def score(self) -> Score:
        c, t = self.cell, self.trial
        result, trace = t.result, t.trace
        metrics = result.metrics
        used = metrics.usage
        check = result.check
        audit = check.assessment if check else None
        check_navigation(t, experiment(c.arm).reuse_navigation)
        if (
            t.key != (c.seed, c.case, Mode.AUTO)
            or result.goal != SCENARIOS[c.case].goal
            or result.engine != "playwright"
            or not result.status.terminal
            or result.error_code in {"model_http", "model_unavailable", "browser_missing"}
            or (result.status == Status.SUCCEEDED and not t.success)
            or not 0 < len(trace) == metrics.steps <= experiment(c.arm).budget.steps
            or [s.index for s in trace] != list(range(1, len(trace) + 1))
            or used.calls < 1
            or used.tokens < 1
            or used.calls + metrics.navigation_reuses < metrics.steps
            or sum(s.tokens for s in trace) > used.tokens
        ):
            raise ValueError(f"轨迹、计量或身份不匹配 {c}")
        if (
            result.status != Status.TIMEOUT
            and result.error_code not in {"browser_error", "blocked", "page_changed"}
            and (
                used.calls + metrics.navigation_reuses != metrics.steps
                or sum(s.tokens for s in trace) != used.tokens
            )
        ):
            raise ValueError(f"调用和轨迹不一致 {c}")
        if t.success and (
            not audit or not audit.answer or not audit.state or not audit.effects or not audit.order
        ):
            raise ValueError("成功任务必须有独立四项核验")
        return {
            "case": c.case,
            "seed": c.seed,
            "arm": c.arm,
            "position": c.position,
            "passed": int(t.success),
            "calls": used.calls,
            "reuse": metrics.navigation_reuses,
            "tokens": used.tokens,
            "elapsed_ms": metrics.elapsed_ms,
            "invalid": sum(s.outcome == "invalid_decision" for s in trace),
            "adapted": sum(bool(s.adapted) and not s.reused for s in trace),
            "replans": metrics.replans,
            "prevented": sum(bool(s.effect and s.effect.status == "prevented") for s in trace),
            "unknown": sum(bool(s.effect and s.effect.status == "unknown") for s in trace),
            "extra": int(audit is not None and audit.effects is False),
            "missing_audit": int(audit is None or audit.effects is None),
        }


def load(folder: Path, plan: Plan, *, partial: bool = False) -> list[Point]:
    plan.verify()
    data = (folder / "records.jsonl").read_bytes()
    if data and not data.endswith(b"\n"):
        raise ValueError("检查点末行不完整，原始文件保留")
    rows = [Point.model_validate_json(r) for r in data.splitlines()]
    cells = grid()
    if [r.cell for r in rows] != (cells[: len(rows)] if partial else cells) or len(
        {r.trial.result.id for r in rows}
    ) != len(rows):
        raise ValueError("运行顺序、配对或记录编号不一致")
    for row in rows:
        row.score()
    return rows


def describe(rows: list[Score]) -> dict[str, int | float]:
    times = sorted(int(r["elapsed_ms"]) for r in rows)
    totals = {
        key: sum(int(r[key]) for r in rows)
        for key in (
            "passed",
            "calls",
            "reuse",
            "invalid",
            "adapted",
            "replans",
            "prevented",
            "unknown",
            "extra",
            "missing_audit",
            "tokens",
            "elapsed_ms",
        )
    }
    return totals | {
        "tasks": len(rows),
        "any_invalid": sum(bool(r["invalid"]) for r in rows),
        "p50_ms": statistics.median(times),
        "p95_ms": times[math.ceil(len(times) * 0.95) - 1],
    }


def contrast(first: list[Score], second: list[Score]) -> dict[str, int | float]:
    metrics: dict[str, int | float] = {"gained": 0, "lost": 0, "both": 0, "neither": 0}
    differences: list[int] = []
    for a, b in zip(first, second, strict=True):
        if (a["seed"], a["case"]) != (b["seed"], b["case"]):
            raise ValueError("只能比较相同任务和种子")
        group = (
            ("both" if b["passed"] else "lost")
            if a["passed"]
            else ("gained" if b["passed"] else "neither")
        )
        metrics[group] += 1
        differences.append(int(b["elapsed_ms"]) - int(a["elapsed_ms"]))
    metrics["median_delta_ms"] = statistics.median(differences)
    metrics["faster"] = sum(d < 0 for d in differences)
    for key in ("calls", "tokens", "invalid", "replans"):
        metrics["delta_" + key] = sum(int(r[key]) for r in second) - sum(int(r[key]) for r in first)
    return metrics


def outputs(folder: Path, plan: Plan) -> dict[str, bytes]:
    points = load(folder, plan)
    scored = [p.score() for p in points]
    by_arm = {a: [r for r in scored if r["arm"] == a] for a in ARMS}
    result = {
        "runner": plan.runner,
        "source": plan.source,
        "records": hashlib.sha256((folder / "records.jsonl").read_bytes()).hexdigest(),
        "arms": {a: describe(group) for a, group in by_arm.items()},
        "pairs": {a + b: contrast(by_arm[a], by_arm[b]) for a, b in CONTRASTS},
    }
    buffer = io.StringIO(newline="")
    table = csv.DictWriter(buffer, fieldnames=list(scored[0]), lineterminator="\n")
    table.writeheader()
    table.writerows(scored)
    return {
        "summary.json": (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode(),
        "runs.csv": buffer.getvalue().encode("utf-8-sig"),
    }


async def capture(folder: Path, port: int, resume: bool) -> None:
    configs = {a: settings(a, port) for a in ARMS}
    async with chromium(configs["A"]) as browser:
        plan = Plan(
            source=fingerprint_code(),
            runner=digest(),
            prompt=prompt_digest(),
            arms={a: metadata(experiment(a), configs[a], browser.version) for a in ARMS},
        )
        plan.verify()
        cells = grid()
        protocol = folder / "protocol.json"
        checkpoint = folder / "records.jsonl"
        if resume:
            if Plan.model_validate_json(protocol.read_bytes()) != plan:
                raise ValueError("不能在不同环境继续该组对照")
            done = len(load(folder, plan, partial=True))
        else:
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
            protocol.write_text(plan.model_dump_json(indent=2) + "\n", encoding="utf-8")
            await asyncio.to_thread(checkpoint.touch, exist_ok=False)
            done = 0
        with checkpoint.open("ab") as stream:
            for index, c in enumerate(cells[done:], done + 1):
                exp = experiment(c.arm)
                req = RunRequest(
                    scenario=c.case,
                    seed=c.seed,
                    mode=Mode.AUTO,
                    record=False,
                    policy=exp.policy,
                    budget=exp.budget,
                    reuse_navigation=exp.reuse_navigation,
                )
                trace = TraceCollector()
                result = await run(req, settings=configs[c.arm], browser=browser, events=trace)
                if result.error_code in {"browser_missing", "model_http", "model_unavailable"}:
                    raise RuntimeError(result.reason)
                t = Trial(
                    case=c.case, seed=c.seed, mode=Mode.AUTO, result=result, trace=trace.trace
                )
                point = Point(cell=c, trial=t)
                score = point.score()
                stream.write(point.model_dump_json().encode() + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
                print(
                    index,
                    len(cells),
                    c.arm,
                    c.case,
                    c.seed,
                    result.status,
                    "invalid",
                    score["invalid"],
                    "calls",
                    score["calls"],
                    "ms",
                    score["elapsed_ms"],
                    flush=True,
                )
    for name, content in outputs(folder, plan).items():
        with (folder / name).open("xb") as file:
            file.write(content)


def check(folder: Path) -> None:
    plan = Plan.model_validate_json((folder / "protocol.json").read_bytes())
    if plan.source != fingerprint_code():
        from reproduce import prepared_source, verify_source

        with prepared_source(plan.source) as source:
            subprocess.run(
                [sys.executable, __file__, "--check", str(folder)],
                env=verify_source(plan.source, source),
                check=True,
            )
        return
    for name, content in outputs(folder, plan).items():
        if (folder / name).read_bytes() != content:
            raise ValueError(f"{name} 与实际轨迹不同")
    print("已核对四种配置的交替运行", len(grid()), plan.source[:12])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--port", type=int, default=8181)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.check:
        if args.resume:
            parser.error("--resume 仅用于已有的本地实验")
        check(args.check)
    else:
        asyncio.run(capture(args.capture, args.port, args.resume))


if __name__ == "__main__":
    main()
