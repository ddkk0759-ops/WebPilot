"""Read-only scoring of a stopped four-arm study. Never turn partial data into the final report."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path

import decision_study as study
import reproduce

from webpilot.eval.benchmark import fingerprint_code


def scored_prefix(folder: Path, plan: study.Plan) -> dict[str, bytes]:
    """Include every complete consecutive four-run block. Keep all other evidence unmodified."""
    points = study.load(folder, plan, partial=True)
    block = len(study.ARMS)
    used = len(points) // block * block
    planned = len(study.grid())
    if used < block * len(study.CASES) or len(points) >= planned:
        raise ValueError("阶段统计需要至少一轮完整任务，全部采集后应使用正式核对")
    scored = [p.score() for p in points[:used]]
    arms = {a: [r for r in scored if r["arm"] == a] for a in study.ARMS}
    body = {
        "source": plan.source,
        "runner": plan.runner,
        "planned": planned,
        "recorded": len(points),
        "paired": used,
        "records": hashlib.sha256((folder / "records.jsonl").read_bytes()).hexdigest(),
        "arms": {a: study.describe(group) for a, group in arms.items()},
        "pairs": {a + b: study.contrast(arms[a], arms[b]) for a, b in study.CONTRASTS},
    }
    rows = io.StringIO(newline="")
    out = csv.DictWriter(rows, fieldnames=list(scored[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(scored)
    return {
        "checkpoint.json": (json.dumps(body, ensure_ascii=False, indent=2) + "\n").encode(),
        "paired.csv": rows.getvalue().encode("utf-8-sig"),
    }


def verify(folder: Path, create: bool) -> None:
    plan = study.Plan.model_validate_json((folder / "protocol.json").read_bytes())
    if plan.source != reproduce.V4_CONSENT:
        raise ValueError("非本次已登记的实验版本")
    if any((folder / f).exists() for f in ("summary.json", "runs.csv")):
        raise ValueError("目录中已有正式结果，不能混用两种口径")
    if plan.source != fingerprint_code():
        with reproduce.prepared_source(plan.source) as source:
            subprocess.run(
                [sys.executable, __file__, "--create" if create else "--check", str(folder)],
                env=reproduce.verify_source(plan.source, source),
                check=True,
            )
        return
    files = scored_prefix(folder, plan)
    for name, content in files.items():
        target = folder / name
        if create and not target.exists():
            with target.open("xb") as f:
                f.write(content)
        if target.read_bytes() != content:
            raise ValueError(f"阶段统计与运行记录不符 {name}")
    result = json.loads(files["checkpoint.json"])
    print(
        "阶段复核通过，已记录",
        result["recorded"],
        "计入",
        result["paired"],
        "原计划",
        result["planned"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--create", type=Path)
    args = parser.parse_args()
    verify(args.create or args.check, bool(args.create))
