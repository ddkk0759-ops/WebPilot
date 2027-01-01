"""Audit all three rounds of the weekday study, including unsuccessful decisions."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import reproduce
from directory_study import digest
from timetable_site import LAYOUTS, Question, schedule
from timetable_study import Score, read

from webpilot.models import Schema
from webpilot.web.trace import read_trace

VERSIONS = {
    "original": reproduce.V5_FRAGMENTS,
    "emphasis": reproduce.V5_EMPHASIS,
    "weekday": reproduce.V5_WEEKDAY,
}


class Attempt(Schema):
    result: Score
    invalid: int
    stale: int
    detail_screen: str
    detail_numbered: bool
    detail_structure: str
    cell_hint: bool


def review(path: Path, q: Question, score: Score) -> Attempt:
    view, steps = read_trace(path)
    if not view.result or view.result.id != score.uid:
        raise ValueError("运行编号不一致")
    detail = next((s for s in steps if s.observation.url == q.destination), None)
    structure = screen = ""
    numbered = hint = False
    if detail:
        obs = detail.observation
        if not obs.preview or not detail.context or obs.truncated:
            raise ValueError(f"缺少到达详情页时的完整记录 {q.key}")
        if any(
            item not in obs.text
            for item in (*q.board.days, *q.board.fields, *q.board.slots[q.index], q.name)
        ):
            raise ValueError(f"详情页缺少原始日期、项目或时刻 {q.key}")
        structure = digest(obs.model_dump_json(exclude={"channels", "rationale"}).encode())
        screen = digest(obs.preview)
        numbered = bool(detail.usage.images)
        hint = "核对同一格的日期" in detail.context.text
        if (
            hint
            and f"日期“{q.day}”、项目“{q.field}”和时刻“{q.expected}”" not in detail.context.text
        ):
            raise ValueError(f"提示与站点单元格不一致 {q.key}")
    return Attempt(
        result=score,
        invalid=sum(s.outcome.code == "invalid_decision" for s in steps),
        stale=sum(s.outcome.code == "stale" for s in steps),
        detail_screen=screen,
        detail_numbered=numbered,
        detail_structure=structure,
        cell_hint=hint,
    )


def compare(root: Path) -> dict[str, list[Attempt]]:
    boards: dict[int, str] = {}
    frames: dict[tuple[str, bool], str] = {}
    details: dict[str, str] = {}
    attempts: set[str] = set()
    groups: dict[str, list[Attempt]] = {}
    browser = ""
    for version, source in VERSIONS.items():
        folder = root / version
        spec = json.loads((folder / "protocol.json").read_bytes())
        if browser and spec["browser"] != browser:
            raise ValueError("浏览器版本不同")
        browser = spec["browser"]
        rows = []
        for q, s in zip(schedule(), read(folder, source), strict=True):
            if s.uid in attempts:
                raise ValueError("不能跨版本重复使用同一次运行")
            attempts.add(s.uid)
            if boards.setdefault(q.topic, s.listed) != s.listed:
                raise ValueError(f"列表与题目或版式相关 {q.key}")
            if frames.setdefault((f"home-{q.topic}", s.numbered), s.screen) != s.screen:
                raise ValueError(f"同种标注下首帧不同 {q.key}")
            a = review(folder / (q.key + ".zip"), q, s)
            if a.detail_screen:
                if details.setdefault(q.key, a.detail_structure) != a.detail_structure:
                    raise ValueError(f"详情页结构不一致 {q.key}")
                if (
                    frames.setdefault((q.key, a.detail_numbered), a.detail_screen)
                    != a.detail_screen
                ):
                    raise ValueError(f"同种标注下详情页截图不同 {q.key}")
            rows.append(a)
        groups[version] = rows
    return groups


def check(root: Path) -> None:
    groups = compare(root)
    print("版本 版式 任务 通过 直接 误入 无效决策 目标失效 日期提示 图片 调用 Token")
    for name, rows in groups.items():
        source = VERSIONS[name]
        with reproduce.prepared_source(source) as src:
            reproduce.verify_source(source, src)
        for layout in (*LAYOUTS, "all"):
            part = [a for a in rows if layout == "all" or a.result.key.startswith(layout + "-")]
            print(
                name,
                layout,
                len(part),
                *(sum(getattr(r.result, k) for r in part) for k in ("passed", "direct", "wrong")),
                *(sum(getattr(r, k) for r in part) for k in ("invalid", "stale", "cell_hint")),
                *(sum(getattr(r.result, k) for r in part) for k in ("images", "calls", "tokens")),
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--run", type=Path)
    parser.add_argument("--port", type=int, default=8181)
    args = parser.parse_args()
    if args.run:
        if args.run.exists():
            parser.error("请指定未使用的目录")
        for name, source in VERSIONS.items():
            subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("timetable_study.py")),
                    "--run",
                    str(args.run / name),
                    "--source",
                    source,
                    "--port",
                    str(args.port),
                ],
                check=True,
            )
    check(args.check or args.run)


if __name__ == "__main__":
    main()
