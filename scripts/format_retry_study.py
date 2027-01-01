"""Replay only the immediate post-format-error proposal, never dispatch a model action.

The cohort uses the earliest eligible trace per (study, question) in the fixed
version order below. Only the prior error and current observation affect selection.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

import directory_site
import hours_transfer
import httpx
import reproduce
import timetable_site
from directory_study import MODEL, digest, save
from pydantic import BaseModel, ConfigDict, Field

from webpilot.agent.context import Turn
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import model_payload, parse_move
from webpilot.agent.planner import PlannerError
from webpilot.config import ModelConfig
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Observation, Tool
from webpilot.web.trace import read_trace

BASE = Path(__file__).resolve().parents[1] / "reports"
ENGINE = reproduce.V5_WEEKDAY
MARK = "截图中蓝底白字为控件编号"
# Within-question crossover, balanced across four successive questions.
ARMS = ("object_image", "object_text", "schema_image", "schema_text")
ORDER = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
Question = directory_site.Visit | hours_transfer.Question | timetable_site.Question


@dataclass(frozen=True)
class Case:
    key: str
    path: str
    checksum: str
    index: int
    goal: str
    expected: str
    context: str
    obs: Observation
    steps_left: int
    tokens_left: int
    accepts: Callable[[str], bool]

    def payload(self, arm: str) -> dict[str, Any]:
        schema = arm.startswith("schema_")
        visual = arm.endswith("_image")
        prompt = (
            self.context
            if visual
            else "\n".join(line for line in self.context.split("\n") if line != MARK)
        )
        obs = self.obs.model_copy(update={"image": self.obs.preview if visual else None})
        turn = Turn(
            self.goal, obs, TraceMemory(goal=self.goal), self.steps_left, self.tokens_left, prompt
        )
        config = ModelConfig(
            model=MODEL, response_format="json_schema" if schema else "json_object"
        )
        body, _ = model_payload(turn, config)
        return body


def boards() -> Iterator[tuple[str, tuple[str, ...], list[Question]]]:
    yield "directory-v5", ("v4", "v5", "rows", "route", "time"), list(directory_site.schedule())
    yield "transfer-v5", ("v4", "time", "lookup", "terms"), list(hours_transfer.schedule())
    yield "timetable-v5", ("original", "emphasis", "weekday"), list(timetable_site.schedule())


def _match(q: Question, text: str) -> bool:
    if isinstance(q, directory_site.Visit):
        return q.correct(text)
    if isinstance(q, hours_transfer.Question):
        return q.accepted(text)
    return text.strip() == q.expected


def extract(root: Path, study: str, version: str, q: Question) -> Case | None:
    path = root / study / version / (q.key + ".zip")
    view, steps = read_trace(path)
    profile = view.profile
    if (
        not profile
        or not profile.local
        or profile.model != MODEL
        or profile.response_format != "json_object"
        or view.request != q.request()
    ):
        raise ValueError("原始题目或推理配置不一致")
    for previous, current in pairwise(steps):
        if previous.outcome.code != "invalid_decision" or current.usage.calls != 1:
            continue
        obs = current.observation
        context = current.context
        # Only the first model retry, on a known, unchanged detail page.
        if (
            q.destination == directory_site.HOME
            or obs.url != q.destination
            or obs.fingerprint != previous.observation.fingerprint
            or previous.usage.images
            or current.usage.images != 1
            or obs.truncated
            or not obs.preview
            or not context
            or context.text.splitlines().count(MARK) != 1
            or obs.rationale != "上一步遇到歧义，补充截图"
            or q.expected not in obs.text
            or q.name not in obs.text
        ):
            return None
        return Case(
            key=f"{study}/{q.key}",
            path=path.relative_to(root).as_posix(),
            checksum=digest(path.read_bytes()),
            index=current.index,
            goal=view.request.goal,
            expected=q.expected,
            context=context.text,
            obs=obs,
            steps_left=view.request.budget.steps - current.index + 1,
            tokens_left=view.request.budget.tokens
            - sum(s.usage.tokens for s in steps[: current.index - 1]),
            accepts=lambda text: _match(q, text),
        )
    return None


def cases(root: Path = BASE) -> tuple[list[Case], int]:
    chosen: dict[str, Case] = {}
    hits = 0
    for study, versions, questions in boards():
        for version in versions:
            for q in questions:
                if case := extract(root, study, version, q):
                    hits += 1
                    chosen.setdefault(case.key, case)
    return list(chosen.values()), hits


def grid(items: list[Case]) -> list[tuple[Case, str]]:
    return [(case, ARMS[j]) for i, case in enumerate(items) for j in ORDER[i % 4]]


def sha(body: dict[str, Any]) -> str:
    return digest(
        json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    )


def plan(items: list[Case], hits: int) -> dict[str, Any]:
    files = (
        "format_retry_study.py",
        "directory_site.py",
        "hours_transfer.py",
        "timetable_site.py",
        "directory_study.py",
    )
    return {
        "source": ENGINE,
        "model": MODEL,
        "eligible": hits,
        "runner": {f: digest(Path(__file__).with_name(f).read_bytes()) for f in files},
        "cases": [
            {"key": c.key, "zip": c.path, "sha256": c.checksum, "index": c.index} for c in items
        ],
        "arms": list(ARMS),
        "order": [list(row) for row in ORDER],
    }


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: str
    arm: str
    request_sha256: str
    content: str = Field(max_length=16000)
    finish_reason: str
    prompt_tokens: int = Field(gt=0)
    completion_tokens: int = Field(gt=0)


@dataclass(frozen=True)
class Score:
    valid: bool
    finished: bool
    accepted: bool
    tool: str
    value: str
    tokens: int
    error: str


def score(case: Case, reply: Reply) -> Score:
    tokens = reply.prompt_tokens + reply.completion_tokens
    try:
        action = parse_move(reply.content, case.obs).action
    except PlannerError as error:
        if error.code != "invalid_decision":
            raise
        return Score(False, False, False, "", "", tokens, str(error))
    finished = action.tool == Tool.FINISH
    return Score(
        True,
        finished,
        finished and case.accepts(action.value),
        action.tool.value,
        action.value,
        tokens,
        "",
    )


def read(folder: Path, items: list[Case], hits: int, partial: bool = False) -> list[Reply]:
    if json.loads((folder / "protocol.json").read_bytes()) != plan(items, hits):
        raise ValueError("重试样本、原始轨迹或协议已变化")
    raw = (folder / "replies.jsonl").read_bytes()
    replies = [Reply.model_validate_json(line) for line in raw.splitlines()]
    pairs = grid(items)
    if (
        len(replies) > len(pairs)
        or (not partial and len(replies) != len(pairs))
        or (raw and not raw.endswith(b"\n"))
    ):
        raise ValueError("记录条数或结尾不一致")
    for reply, (case, arm) in zip(replies, pairs[: len(replies)], strict=True):
        if (
            reply.key != case.key
            or reply.arm != arm
            or reply.request_sha256 != sha(case.payload(arm))
        ):
            raise ValueError("问题、顺序或请求内容不一致")
    return replies


def summary(items: list[Case], replies: list[Reply]) -> dict[str, dict[str, int]]:
    result = {}
    for arm in ARMS:
        scores = [score(c, r) for r, (c, a) in zip(replies, grid(items), strict=True) if a == arm]
        result[arm] = {
            "n": len(scores),
            **{
                k: sum(getattr(s, k) for s in scores)
                for k in ("valid", "finished", "accepted", "tokens")
            },
        }
    return result


async def capture(folder: Path, items: list[Case], hits: int, port: int, resume: bool) -> None:
    if fingerprint_code() != ENGINE or not 1 <= port <= 65535:
        raise ValueError("仅在固定源码和有效本机端口执行")
    log = folder / "replies.jsonl"
    if not resume:
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
        save(folder / "protocol.json", plan(items, hits))
        await asyncio.to_thread(log.touch, exist_ok=False)
    if (folder / "summary.json").exists():
        raise ValueError("已完成的实验不能被覆盖")
    start = len(read(folder, items, hits, True))
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}/v1/", timeout=60, trust_env=False, follow_redirects=False
    ) as client:
        models = await client.get("models")
        models.raise_for_status()
        if MODEL not in [m["id"] for m in models.json()["data"]]:
            raise ValueError("本机服务未提供实验所需的模型")
        with log.open("a", encoding="utf-8") as stream:
            for i, (case, arm) in enumerate(grid(items)[start:], start + 1):
                body = case.payload(arm)
                response = await client.post("chat/completions", json=body)
                response.raise_for_status()
                data = response.json()
                choice = data["choices"][0]
                usage = data["usage"]
                reply = Reply(
                    key=case.key,
                    arm=arm,
                    request_sha256=sha(body),
                    content=choice["message"]["content"],
                    finish_reason=choice["finish_reason"],
                    prompt_tokens=usage["prompt_tokens"],
                    completion_tokens=usage["completion_tokens"],
                )
                s = score(case, reply)
                stream.write(reply.model_dump_json() + "\n")
                stream.flush()
                os.fsync(stream.fileno())
                print(i, case.key, arm, s.valid, s.accepted, s.tokens, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--plan", action="store_true")
    parser.add_argument("--port", type=int, default=8181)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.resume and not args.run:
        parser.error("续跑只能用于未完成的采集")
    if fingerprint_code() != ENGINE:
        with reproduce.prepared_source(ENGINE) as src:
            subprocess.run(
                [sys.executable, __file__, *sys.argv[1:]],
                check=True,
                env=reproduce.verify_source(ENGINE, src),
            )
        return
    items, hits = cases()
    print("候选、去重、请求", hits, len(items), len(grid(items)), flush=True)
    if args.plan:
        hashes = [sha(c.payload(arm)) for c, arm in grid(items)]
        print("不同请求", len(set(hashes)))
        return
    folder = args.run or args.check
    if args.run:
        asyncio.run(capture(folder, items, hits, args.port, args.resume))
    replies = read(folder, items, hits)
    result = summary(items, replies)
    result_file = folder / "summary.json"
    expected = {"replies": digest((folder / "replies.jsonl").read_bytes()), "results": result}
    if args.run:
        save(result_file, expected)
    if json.loads(result_file.read_bytes()) != expected:
        raise ValueError("模型输出或统计结果与原始记录不符")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
