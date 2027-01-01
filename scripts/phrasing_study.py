"""Rebuild the 64 frozen text-only prompts and check the independent first-step grades."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import reproduce

from webpilot.agent.context import Turn, make_context
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import model_payload
from webpilot.config import ModelConfig
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Action, Observation, Schema, Tool

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {"v4": reproduce.V4_DIRECT, "v5": reproduce.V5_SPOKEN}
ARCHIVE = "48d1a60258feb49ef724871f985b68a370d56aaf5cea2b443d1bce2257bf122e"
BASE = "https://schedule.webpilot.test"
TASKS = {
    "table": (
        ("碧松馆", "风帆馆", "溪谷馆", "晨光馆"),
        "临时闭馆",
        "查询{}的开放时段。如果该场馆临时闭馆，只回答“临时闭馆”。",
        "我想知道{}几点能入场，碰上临时闭馆就直接回复“临时闭馆”。",
    ),
    "list": (
        ("春江站", "长桥站", "南苑站", "新月站"),
        "暂停服务",
        "查询{}的取件时间。如果该站点暂停服务，只回答“暂停服务”。",
        "我想知道{}几点能取件，碰上暂停服务就直接回复“暂停服务”。",
    ),
}


class Point(Schema):
    key: str
    goal: str
    available: bool
    full: bool
    source: str
    model: str
    browser: str
    context: str
    action: Action | None
    request: str
    href: str | None
    error: str
    correct: bool
    tokens: int

    def check_action(self, obs: Observation, status: str) -> None:
        if (self.action is None) != (self.error == "invalid_decision") or self.error not in {
            "",
            "invalid_decision",
        }:
            raise ValueError("首步提议与错误类型不符")
        a = self.action
        chosen = obs.element(a.target) if a and a.tool == Tool.CLICK else None
        href = chosen.href if chosen else None
        passed = (
            href == BASE + "/point/2"
            if self.available
            else bool(a and a.tool == Tool.FINISH and a.value.strip() == status)
        )
        if href != self.href or passed != self.correct:
            raise ValueError("目标地址或作答得分不符")


def records(folder: Path, arm: str) -> list[Point]:
    return [
        Point.model_validate_json(line)
        for line in (folder / (arm + ".jsonl")).read_bytes().splitlines()
    ]


def validate_records(folder: Path, arm: str) -> None:
    source = SOURCES[arm]
    if source != fingerprint_code():
        raise ValueError("当前源码与实验不符")
    seen: set[str] = set()
    rows = records(folder, arm)
    if len(rows) != 32:
        raise ValueError("每轮应有 32 次独立请求")
    for row in rows:
        kind, rev = row.key.split("-")
        if kind not in TASKS or rev not in {"0", "1"} or row.source != source:
            raise ValueError("场景、顺序或实验版本不符")
        names, status, explicit, spoken = TASKS[kind]
        who = names[2 if row.available else 1]
        if row.goal not in {explicit.format(who), spoken.format(who)}:
            raise ValueError("任务目标不属于给定的两种问法")
        obs = Observation.model_validate_json((folder / (row.key + ".json")).read_bytes())
        expected = [3, 2, 0] if rev == "1" else [0, 2, 3]
        if (
            obs.url != BASE + "/hours"
            or obs.channels != ["dom", "ax"]
            or obs.truncated
            or len(obs.unnumbered) != 1
            or names[1] not in obs.unnumbered[0].row
            or status not in obs.unnumbered[0].row
            or [e.href for e in obs.elements] != [BASE + f"/point/{i}" for i in expected]
            or any(names[i] not in e.context for i, e in zip(expected, obs.elements, strict=True))
        ):
            raise ValueError("目标状态、入口或页面顺序不符")
        row.check_action(obs, status)
        view = obs if row.full else obs.model_copy(update={"unnumbered": []})
        mem = TraceMemory(goal=row.goal)
        context = make_context(row.goal, view, mem, 6200, 9)
        payload, _ = model_payload(Turn(row.goal, view, mem, 9, 80000, context), ModelConfig())
        request = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        if (
            row.context != context
            or request != row.request
            or request in seen
            or row.tokens <= 0
            or row.browser != "161.0.8219.4"
            or row.model != payload["model"]
        ):
            raise ValueError("输入重复或未能按协议还原")
        seen.add(request)


def check(folder: Path) -> None:
    digest = hashlib.sha256()
    files = [f"{key}-{rev}.{ext}" for key in TASKS for rev in (0, 1) for ext in ("json", "png")]
    for name in sorted([*files, "v4.jsonl", "v5.jsonl"]):
        digest.update(name.encode())
        digest.update((folder / name).read_bytes())
    if digest.hexdigest() != ARCHIVE:
        raise ValueError("页面快照或原始记录已改变")
    for arm, source in SOURCES.items():
        with reproduce.prepared_source(source) as src:
            subprocess.run(
                [sys.executable, __file__, "--verify-arm", arm, "--check", str(folder.resolve())],
                env=reproduce.verify_source(source, src),
                check=True,
            )
    for a, b in zip(records(folder, "v4"), records(folder, "v5"), strict=True):
        if (a.key, a.goal, a.available, a.full) != (b.key, b.goal, b.available, b.full):
            raise ValueError("两轮的目标、页面或输入不同")
        if not a.full and a.request != b.request:
            raise ValueError("删减对照的实际请求不一致")
    print("两轮各 32 个首步提议已复算")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", type=Path, default=ROOT / "reports/phrasing-v5")
    p.add_argument("--verify-arm", choices=list(SOURCES), help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.verify_arm:
        validate_records(args.check, args.verify_arm)
    else:
        check(args.check)


if __name__ == "__main__":
    main()
