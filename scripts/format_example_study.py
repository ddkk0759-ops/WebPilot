"""Use a conditional finish example, then verify all three retries together."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import format_feedback_study as feedback
import format_retry_study as retry
import reproduce
from directory_study import digest, save

from webpilot.eval.benchmark import fingerprint_code

EXAMPLE = (
    "上一步格式无效，未执行动作。若原问题所需的信息已经齐全，按这个格式作答，"
    "将示例中的“原文”换成页面上对应的值。\n"
    '{"plan":[],"intent":"回答用户","tool":"finish","target":null,"value":"原文"}\n'
    "只写用户所问的字段值，不添加地点、标签或说明。信息不足则继续查找，不要猜。"
)


def with_example(items: list[retry.Case]) -> list[retry.Case]:
    return [replace(case, context=case.context + "\n" + EXAMPLE) for case in items]


def report(folder: Path, items: list[retry.Case], replies: list[retry.Reply]) -> dict[str, Any]:
    return {
        "runner": digest(Path(__file__).read_bytes()),
        "example": EXAMPLE,
        "replies": digest((folder / "replies.jsonl").read_bytes()),
        "results": retry.summary(items, replies),
    }


def groups(items: list[retry.Case]) -> dict[str, list[retry.Case]]:
    variants = {
        "retry": items,
        "feedback": feedback.with_feedback(items),
        "example": with_example(items),
    }
    requests = [
        retry.sha(c.payload(arm)) for cases in variants.values() for c, arm in retry.grid(cases)
    ]
    if not requests or len(set(requests)) != len(requests):
        raise ValueError("预期三轮各题各配置对应不同的请求")
    return variants


def verify(folder: Path, name: str, cases: list[retry.Case], hits: int) -> list[retry.Reply]:
    replies = retry.read(folder, cases, hits)
    if name == "retry":
        result = {
            "replies": digest((folder / "replies.jsonl").read_bytes()),
            "results": retry.summary(cases, replies),
        }
    elif name == "feedback":
        result = feedback.report(folder, cases, replies)
    elif name == "example":
        result = report(folder, cases, replies)
    else:
        raise ValueError("未知重试实验")
    if json.loads((folder / "summary.json").read_bytes()) != result:
        raise ValueError(f"{name} 的提示、模型输出或统计与原始记录不符")
    return replies


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--check-all", type=Path, metavar="REPORTS")
    mode.add_argument("--plan", action="store_true")
    parser.add_argument("--port", type=int, default=8181)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.resume and not args.run:
        parser.error("续跑只能用于未完成的采集")
    if fingerprint_code() != retry.ENGINE:
        with reproduce.prepared_source(retry.ENGINE) as src:
            subprocess.run(
                [sys.executable, __file__, *sys.argv[1:]],
                check=True,
                env=reproduce.verify_source(retry.ENGINE, src),
            )
        return
    items, hits = retry.cases(args.check_all or retry.BASE)
    variants = groups(items)
    cases = variants["example"]
    print("候选、去重、每轮请求", hits, len(cases), len(retry.grid(cases)), flush=True)
    if args.plan:
        print(EXAMPLE)
    elif args.run:
        asyncio.run(retry.capture(args.run, cases, hits, args.port, args.resume))
        replies = retry.read(args.run, cases, hits)
        save(args.run / "summary.json", report(args.run, cases, replies))
        verify(args.run, "example", cases, hits)
        print(json.dumps(retry.summary(cases, replies), indent=2))
    else:
        for name, samples in variants.items():
            replies = verify(args.check_all / f"format-{name}-v5", name, samples, hits)
            print(name, retry.summary(samples, replies))


if __name__ == "__main__":
    main()
