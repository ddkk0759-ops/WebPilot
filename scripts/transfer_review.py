"""Audit and optionally rerun the transfer experiment in a fresh directory."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import reproduce
from hours_transfer import BOARDS, schedule
from transfer_study import Score, read, run

VERSIONS = {
    "v4": reproduce.V4_DIRECT,
    "time": reproduce.V5_TIME,
    "lookup": reproduce.V5_LOOKUP,
    "terms": reproduce.V5_TERMS,
}
COLUMNS = (
    "passed",
    "direct",
    "wrong",
    "reached",
    "first_value",
    "first_pass",
    "images",
    "calls",
    "tokens",
)


def compare(root: Path) -> dict[str, list[Score]]:
    browser = ""
    groups = {}
    layouts: dict[tuple[str, int], str] = {}
    images: dict[tuple[str, int, bool], str] = {}
    for arm, source in VERSIONS.items():
        folder = root / arm
        info = json.loads((folder / "protocol.json").read_bytes())
        if browser and info["browser"] != browser:
            raise ValueError("混用了不同的浏览器版本")
        browser = info["browser"]
        rows = read(folder, source)
        for q, s in zip(schedule(), rows, strict=True):
            key = (q.layout, q.edition)
            if s.structure != layouts.setdefault(key, s.structure):
                raise ValueError(f"初始列表、文字或可交互控件不同 {s.key}")
            if s.screen != images.setdefault((*key, s.numbered), s.screen):
                raise ValueError(f"首屏图片不同 {s.key}")
        groups[arm] = rows
    return groups


def check(root: Path) -> None:
    groups = compare(root)
    print("版本 场景 任务 通过 直接 误入 到达或留页 首答含值 首答通过 图片 调用 Token")
    for arm, rows in groups.items():
        with reproduce.prepared_source(VERSIONS[arm]) as src:
            reproduce.verify_source(VERSIONS[arm], src)
        for layout in [*BOARDS, "total"]:
            part = [r for r in rows if layout == "total" or r.key.startswith(layout + "-")]
            print(arm, layout, len(part), *(sum(getattr(s, c) for s in part) for c in COLUMNS))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--port", type=int, default=8181)
    args = parser.parse_args()
    if args.run:
        if args.run.exists():
            parser.error("请指定未使用的输出目录")
        total = len(schedule())
        run(args.run / "v4", VERSIONS["v4"], args.port, total // 2, False)
        run(args.run / "time", VERSIONS["time"], args.port, total, False)
        run(args.run / "v4", VERSIONS["v4"], args.port, total, True)
        for name, source in VERSIONS.items():
            if name not in ("v4", "time"):
                run(args.run / name, source, args.port, total, False)
    check(args.run or args.check)


if __name__ == "__main__":
    main()
