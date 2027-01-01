"""Paired answer tests on real receipts. No model, reward or website state changes."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal

import audit_answers

from webpilot.eval.benchmark import fingerprint_code
from webpilot.lab.intent import EXPECTED
from webpilot.lab.verify import evaluate_lab
from webpilot.lab.world import make_world
from webpilot.models import Schema

ROOT = Path(__file__).resolve().parents[1]
RECEIPTS = ROOT / "reports/verification/fresh.jsonl"
CASES = ROOT / "reports/claims-v4/cases.tsv"
SPLITS = {
    "development": (CASES, CASES.with_name("review.json")),
    "transfer": (CASES.with_name("transfer.tsv"), CASES.with_name("transfer.json")),
}


class Example(Schema):
    seed: int
    case: str
    label: Literal["accept", "reject", "incomplete"]
    focus: str
    answer: str


def read_examples(path: Path) -> list[Example]:
    with path.open(encoding="utf-8", newline="") as stream:
        rows = [Example.model_validate(r) for r in csv.DictReader(stream, delimiter="\t")]
    if (
        not rows
        or len({(r.seed, r.case, r.answer.strip()) for r in rows}) != len(rows)
        or any(not r.answer.strip() or not r.focus.strip() for r in rows)
    ):
        raise ValueError("回答样例缺失或重复")
    return rows


def grade(split: str) -> dict[str, Any]:
    receipts = audit_answers.load([RECEIPTS])
    outcomes = []
    for row in read_examples(SPLITS[split][0]):
        receipt = receipts.get((row.case, row.seed))
        if not receipt:
            raise ValueError("找不到样例的同种子回执")
        result = evaluate_lab(
            EXPECTED[row.case],
            make_world(row.seed),
            row.answer,
            receipt.visible,
            receipt.path,
            receipt.state,
            set(receipt.visited),
        )
        outcomes.append(
            "accept" if result.passed else "reject" if result.independent else "unclear"
        )
    return {"source": fingerprint_code(), "verdicts": outcomes}


def snapshot(source: str, split: str) -> list[str]:
    import reproduce

    if source == fingerprint_code():
        sample = grade(split)
    else:
        with reproduce.prepared_source(source) as base:
            env = reproduce.verify_source(source, base)
            sample = json.loads(
                subprocess.check_output(
                    [sys.executable, str(Path(__file__).resolve()), "--grade", "--split", split],
                    env=env,
                    cwd=ROOT,
                )
            )
    if sample["source"] != source:
        raise ValueError("复核时使用的代码与预期不符")
    return list(sample["verdicts"])


def summarize(rows: list[Example], verdicts: list[str]) -> dict[str, Any]:
    counts = {}
    for label in ("accept", "reject", "incomplete"):
        filtered = [v for r, v in zip(rows, verdicts, strict=True) if r.label == label]
        counts[label] = {
            "total": len(filtered),
            "accepted": filtered.count("accept"),
            "rejected": filtered.count("reject"),
            "unclear": filtered.count("unclear"),
        }
    return counts


def review(target: str, split: str) -> dict[str, Any]:
    from reproduce import V3

    source_cases = SPLITS[split][0]
    rows = read_examples(source_cases)
    if split == "transfer":
        earlier = read_examples(CASES)
        if {r.seed for r in earlier} & {r.seed for r in rows} or {r.answer for r in earlier} & {
            r.answer for r in rows
        }:
            raise ValueError("追加样例与开发样例存在重复文本或种子")
    versions = {}
    for name, source in (("v3", V3), ("candidate", target)):
        verdicts = snapshot(source, split)
        versions[name] = {
            "source": source,
            "counts": summarize(rows, verdicts),
            "mismatched_lines": [
                i
                for i, (r, v) in enumerate(zip(rows, verdicts, strict=True), start=2)
                if (r.label == "accept") != (v == "accept")
            ],
            "verdicts": verdicts,
        }
    return {
        "cases_sha256": hashlib.sha256(source_cases.read_bytes()).hexdigest(),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "split": split,
        "receipts_sha256": hashlib.sha256(RECEIPTS.read_bytes()).hexdigest(),
        "versions": versions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--grade", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--check", action="store_true", help="按报告中的两个源码版本重算")
    mode.add_argument("--save", action="store_true", help="写入新的离线对照报告")
    parser.add_argument("--split", choices=list(SPLITS), default="development")
    args = parser.parse_args()
    path = SPLITS[args.split][1]
    if args.grade:
        print(json.dumps(grade(args.split)))
        return
    if args.check:
        saved = json.loads(path.read_bytes())
        data = review(saved["versions"]["candidate"]["source"], args.split)
        if data != saved:
            parser.error("样例、回执或复核结果与已保存报告不同")
    else:
        data = review(fingerprint_code(), args.split)
    if args.save:
        with path.open("x", encoding="utf-8") as output:
            output.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    for version, result in data["versions"].items():
        print(version, result["source"][:12], result["counts"])
        print("意外放行或未认可的行号", result["mismatched_lines"])


if __name__ == "__main__":
    main()
