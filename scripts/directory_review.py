"""Compare full runs after row discovery and selective screenshot changes.

Use the original directory capture and grading code for every arm. Archive
the original two arms as well, including failures. Nothing here changes
the site, actions or scoring.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path

import directory_study as study
import reproduce
from directory_site import HOME, schedule

from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Schema, Tool
from webpilot.web.trace import read_trace

EXTRA = {"rows": reproduce.V5_DISCOVERY, "route": reproduce.V5_ROUTING, "time": reproduce.V5_TIME}
VERSIONS = {**study.SOURCES, **EXTRA}
ROOT = Path(__file__).resolve().parents[1]


class Audit(Schema):
    score: study.Score
    initial_rows: int
    initial_image: bool
    total_images: int
    first_rejection_with_time: bool
    structure: str


def audit(path: Path, score: study.Score, available: bool, expected: str) -> Audit:
    view, steps = read_trace(path)
    initial = steps[0].observation
    # An unnumbered row and a channel choice are the deliberate interventions.
    # All other first-step fields (including boxes, values and visible text)
    # must match between versions and across the four goals for this page.
    structure = initial.model_dump_json(exclude={"unnumbered", "channels", "rationale"})
    if initial.url != HOME or initial.truncated:
        raise ValueError("初态不是完整的地点列表")
    first_finish = next(
        (s for s in steps if s.decision and s.decision.action.tool == Tool.FINISH), None
    )
    rejected = bool(
        available
        and first_finish
        and first_finish.decision
        and first_finish.outcome.code == "verification_failed"
        and expected in first_finish.decision.action.value
    )
    return Audit(
        score=score,
        initial_rows=len(initial.unnumbered),
        initial_image=bool(steps[0].usage.images),
        total_images=view.metrics.usage.images,
        first_rejection_with_time=rejected,
        structure=study.digest(structure.encode()),
    )


def compare(folder: Path) -> dict[str, list[Audit]]:
    observations: dict[tuple[str, int], str] = {}
    pictures: dict[tuple[str, int, bool], str] = {}
    summary = {}
    browser = ""
    for arm, source in VERSIONS.items():
        directory = folder / arm
        spec = json.loads((directory / "protocol.json").read_bytes())
        if browser and spec["browser"] != browser:
            raise ValueError("浏览器版本不一致")
        browser = spec["browser"]
        scores = study.read(directory, source)
        records = []
        for v, s in zip(schedule(), scores, strict=True):
            a = audit(directory / (v.key + ".zip"), s, v.available, v.expected)
            group = (v.category, v.shift)
            if observations.setdefault(group, a.structure) != a.structure:
                raise ValueError(f"地点页面、控件或排列不同 {v.key}")
            # A numbered model image differs from an unnumbered replay frame.
            # Check exact pixels within each rendering convention.
            if pictures.setdefault((*group, a.initial_image), s.screen) != s.screen:
                raise ValueError(f"同类首帧不一致 {v.key}")
            records.append(a)
        summary[arm] = records
    return summary


def check(folder: Path) -> None:
    result = compare(folder)
    for arm, rows in result.items():
        with reproduce.prepared_source(VERSIONS[arm]) as src:
            reproduce.verify_source(VERSIONS[arm], src)
        print(
            arm,
            len(rows),
            "通过",
            sum(a.score.passed for a in rows),
            "误入",
            sum(a.score.wrong_site for a in rows),
            "首次观察有行信息",
            sum(bool(a.initial_rows) for a in rows),
            "图片",
            sum(a.total_images for a in rows),
            "调用",
            sum(a.score.calls for a in rows),
            "Token",
            sum(a.score.tokens for a in rows),
        )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path, help="各组共同的父目录")
    mode.add_argument("--check", type=Path)
    mode.add_argument("--run", type=Path, help="从对应源码快照在新目录运行所有或指定版本")
    p.add_argument("--version", choices=list(VERSIONS))
    p.add_argument("--port", type=int, default=8181)
    p.add_argument("--until", type=int, default=len(schedule()))
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    if args.check:
        check(args.check)
        return
    if args.run:
        versions = [args.version] if args.version else list(VERSIONS)
        if not args.resume and any((args.run / arm).exists() for arm in versions):
            p.error("输出已存在，请指定新目录，或用 --resume 校验后续跑")
        for arm in versions:
            source = VERSIONS[arm]
            cmd = [
                sys.executable,
                str(Path(__file__).resolve()),
                "--capture",
                str(args.run.resolve()),
                "--version",
                arm,
                "--port",
                str(args.port),
                "--until",
                str(args.until),
            ]
            if args.resume and (args.run / arm).exists():
                cmd.append("--resume")
            print("运行版本", arm, flush=True)
            with reproduce.prepared_source(source) as src:
                subprocess.run(cmd, env=reproduce.verify_source(source, src), check=True)
        if not args.version and args.until == len(schedule()):
            check(args.run)
        return
    if not args.version or fingerprint_code() != VERSIONS[args.version]:
        p.error("请使用 --version 指定与 PYTHONPATH 一致的已封存版本")
    # Extend registration for this capture process only. The original two-arm
    # comparison remains callable without any new experiments installed.
    study.SOURCES.update(EXTRA)
    asyncio.run(study.capture(args.capture / args.version, args.port, args.until, args.resume))


if __name__ == "__main__":
    main()
