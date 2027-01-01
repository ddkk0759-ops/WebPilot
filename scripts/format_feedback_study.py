"""Repeat the frozen format retry study with one extra line of feedback."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import format_retry_study as retry
import reproduce
from directory_study import digest, save

from webpilot.eval.benchmark import fingerprint_code

# Frozen separately from runtime prompts, like the original recorded contexts.
FEEDBACK = (
    "上一步格式无效，未执行动作。请核对原问题。若已有全部证据且任务已完成，"
    "用 finish 回答，target 写 null，value 只写用户要求的答案。"
    "证据不足则继续原任务。text、read、answer 都不是工具。"
)


def with_feedback(items: list[retry.Case]) -> list[retry.Case]:
    return [replace(case, context=case.context + "\n" + FEEDBACK) for case in items]


def report(folder: Path, items: list[retry.Case], replies: list[retry.Reply]) -> dict[str, Any]:
    return {
        "runner": digest(Path(__file__).read_bytes()),
        "feedback": FEEDBACK,
        "replies": digest((folder / "replies.jsonl").read_bytes()),
        "results": retry.summary(items, replies),
    }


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
    if fingerprint_code() != retry.ENGINE:
        with reproduce.prepared_source(retry.ENGINE) as src:
            subprocess.run(
                [sys.executable, __file__, *sys.argv[1:]],
                check=True,
                env=reproduce.verify_source(retry.ENGINE, src),
            )
        return
    base, hits = retry.cases()
    items = with_feedback(base)
    grid = retry.grid(items)
    hashes = {retry.sha(c.payload(arm)) for c, arm in grid}
    if len(hashes) != len(grid) or any(
        retry.sha(c.payload(arm)) in hashes for c, arm in retry.grid(base)
    ):
        raise ValueError("重试请求没有保留预期差异")
    print("候选、去重、请求", hits, len(items), len(grid), flush=True)
    if args.plan:
        print(FEEDBACK)
        return
    folder = args.run or args.check
    if args.run:
        asyncio.run(retry.capture(folder, items, hits, args.port, args.resume))
    replies = retry.read(folder, items, hits)
    expected = report(folder, items, replies)
    result_file = folder / "summary.json"
    if args.run:
        save(result_file, expected)
    if json.loads(result_file.read_bytes()) != expected:
        raise ValueError("纠错提示、模型输出或统计结果与原始记录不符")
    print(json.dumps(expected["results"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
