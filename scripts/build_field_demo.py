"""Generate the static, offline field-check exercise using the live DOM reader."""

from __future__ import annotations

import argparse
import base64
import json
from dataclasses import asdict
from pathlib import Path

from field_cases import EXAMPLES, cases
from field_report import embedded_evidence
from field_study import FIXTURES, RECORDS, fixture_hash, summarize
from matching_cases import manifest
from matching_study import DATA, MANIFEST, score

from webpilot.web.reliability import script_hash

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "scripts" / "showcase"
ENGINE = ROOT / "src" / "webpilot"


def build() -> str:
    multi = json.loads((DATA / "after.json").read_text(encoding="utf-8"))
    numbers = score(multi["rows"])
    if (
        multi["manifest"] != MANIFEST
        or manifest() != MANIFEST
        or numbers != multi["scores"]
        or numbers["total"] != numbers["exact"]
    ):
        raise ValueError("多条件核验与归档不一致")
    matrix = numbers["by_expected"]
    report = json.loads(RECORDS.read_text(encoding="utf-8"))
    batch = cases()
    scores = summarize(report["rows"])
    if (
        report["fixtures"] != FIXTURES
        or fixture_hash(batch) != FIXTURES
        or scores != report["summary"]
        or len(batch) != len(report["rows"])
    ):
        raise ValueError("字段实验的题目或汇总不匹配")
    for case, row in zip(batch, report["rows"], strict=True):
        if (
            case.key != row["id"]
            or case.proposal != row["proposal"]
            or row["actual"] != row["expected"]
            or row["expected"] != case.expected
        ):
            raise ValueError("字段演示与归档结果不一致")
    source = (SOURCE / "field.js").read_text("utf-8")
    for key, value in {
        "COLLECT": (ENGINE / "browser" / "collect.js").read_text("utf-8"),
        "FIELD": (ENGINE / "browser" / "field.js").read_text("utf-8"),
        "SCHEDULE": embedded_evidence(asdict(EXAMPLES[0])),
    }.items():
        marker = f"/* {key} */ null"
        if source.count(marker) != 1 or "</script" in value.lower():
            raise ValueError("字段演示脚本不匹配")
        source = source.replace(marker, value)
    logo = base64.b64encode((ENGINE / "web/static/mark.svg").read_bytes()).decode("ascii")
    template = (SOURCE / "field.html").read_text("utf-8")
    for field, text in {
        "MARK": "data:image/svg+xml;base64," + logo,
        "HASH": script_hash(source.encode()),
        "CSS": (SOURCE / "field.css").read_text("utf-8"),
        "SCRIPT": source,
        "COUNT": str(len(batch)),
        "MULTI_COUNT": str(numbers["total"]),
        "MULTI_ACCEPT": str(matrix["accept"]["accept"]),
        "MULTI_REJECT": str(matrix["reject"]["reject"]),
        "MULTI_CLARIFY": str(matrix["clarify"]["clarify"]),
        "MULTI_UNKNOWN": str(matrix["unknown"]["unknown"]),
        "PASSED": str(scores["accept"]["total"]),
        "WRONG": str(scores["reject"]["total"]),
        "UNSURE": str(scores["abstain"]["total"]),
        "HITS": str(scores["reject"]["text_hits"]),
    }.items():
        if f"%%{field}%%" not in template:
            raise ValueError(f"字段演示模板缺少 {field}")
        template = template.replace(f"%%{field}%%", text)
    return template


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        page = build()
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as stream:
            stream.write(page)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
