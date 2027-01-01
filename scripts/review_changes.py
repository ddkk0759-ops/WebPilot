"""After seeing the transfer errors, retain both the first results and the regression run."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Literal

import claims_review
import reproduce

from webpilot.eval.benchmark import fingerprint_code
from webpilot.lab.intent import Intent, parse_goal
from webpilot.lab.writes import WriteGuard
from webpilot.models import Schema

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "reports/claims-v4"
INPUT = FOLDER / "commands.jsonl"
OUTPUT = FOLDER / "regression.json"


class Pair(Schema):
    group: Literal["qty", "price", "time", "check", "pending"]
    denied: str
    allowed: str
    expected: Intent


def pairs() -> list[Pair]:
    rows = [Pair.model_validate_json(r) for r in INPUT.read_bytes().splitlines()]
    phrases = [s for row in rows for s in (row.denied, row.allowed)]
    if len(rows) != 28 or len(set(phrases)) != len(phrases) or any(not s.strip() for s in phrases):
        raise ValueError("指令对照需要 28 对不重复的句子")
    return rows


def permissions() -> dict[str, Any]:
    def read(goal: str) -> dict[str, Any] | None:
        want = WriteGuard(goal).want
        if want != parse_goal(goal):
            raise ValueError("执行端与解析器不一致")
        return want.model_dump(mode="json", exclude_defaults=True) if want else None

    return {
        "source": fingerprint_code(),
        "decisions": [
            {"denied": read(row.denied), "allowed": read(row.allowed)} for row in pairs()
        ],
    }


def commands(source: str) -> dict[str, Any]:
    with reproduce.prepared_source(source) as archive:
        raw = subprocess.check_output(
            [sys.executable, str(Path(__file__).resolve()), "--read"],
            cwd=ROOT,
            env=reproduce.verify_source(source, archive),
        )
    result: dict[str, Any] = json.loads(raw)
    if result["source"] != source:
        raise ValueError("解析版本与记录不一致")
    results: Counter[str] = Counter({"allowed_match": 0, "denied_authorized": 0})
    for row, item in zip(pairs(), result["decisions"], strict=True):
        results["allowed_match"] += item["allowed"] == row.expected.model_dump(
            mode="json", exclude_defaults=True
        )
        results["denied_authorized"] += bool(item["denied"])
    return {**result, **results}


def review(source: str) -> dict[str, Any]:
    results = {}
    for split, (_, path) in claims_review.SPLITS.items():
        original = json.loads(path.read_bytes())
        if original["versions"]["candidate"]["source"] != reproduce.V4:
            raise ValueError("初测未使用固定的 V4 初版")
        updated = claims_review.review(source, split)
        for key in ("cases_sha256", "receipts_sha256", "runner_sha256"):
            if original[key] != updated[key]:
                raise ValueError("初测和回归测试的输入或评分方式不同")
        if original["versions"]["v3"] != updated["versions"]["v3"]:
            raise ValueError("V3 基线与原报告不符")
        results[split] = updated["versions"]["candidate"]
    return {
        "type": "development-regression",
        "source": source,
        "commands_sha256": hashlib.sha256(INPUT.read_bytes()).hexdigest(),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "answers": results,
        "commands": {
            "before": commands(reproduce.V4),
            "after": commands(source),
            "total": len(pairs()),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--read", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--save", action="store_true")
    args = parser.parse_args()
    if args.read:
        print(json.dumps(permissions()))
        return
    saved = json.loads(OUTPUT.read_bytes()) if args.check else None
    result = review(saved["source"] if saved else fingerprint_code())
    if args.check and result != saved:
        parser.error("指令或回答回归报告与记录不符")
    if args.save:
        with OUTPUT.open("x", encoding="utf-8") as file:
            file.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    for name, data in result["answers"].items():
        print(name, data["counts"])
    for stage in ("before", "after"):
        data = result["commands"][stage]
        print(
            stage,
            "明确指令匹配",
            data["allowed_match"],
            "不明确指令误授权",
            data["denied_authorized"],
        )


if __name__ == "__main__":
    main()
