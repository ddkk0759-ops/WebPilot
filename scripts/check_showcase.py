"""Check generated offline pages together, before packaging or running browser tests."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from pathlib import Path

import build_brief
import build_changes_demo
import build_field_demo
import build_form_demo
import build_grid_demo
import build_lookup_demo
import build_tour

DOCS = Path(__file__).resolve().parents[1] / "docs"
BUILDERS: dict[str, Callable[[], str]] = {
    "changes.html": build_changes_demo.build,
    "field.html": build_field_demo.build,
    "forms.html": build_form_demo.build,
    "grid.html": build_grid_demo.build,
    "lookup.html": build_lookup_demo.build,
    "index.html": build_tour.build,
    "brief.html": build_brief.build,
}


def verify(pages: Mapping[str, bytes] | None = None, *, out: Path | None = None) -> None:
    """Compare the exact files being packaged or stage fresh copies outside docs/."""
    if out:
        out.mkdir(parents=True, exist_ok=False)
    stale = []
    for name, builder in BUILDERS.items():
        expected = builder().encode()
        if out:
            with (out / name).open("xb") as handle:
                handle.write(expected)
            continue
        actual = pages.get(name) if pages is not None else (DOCS / name).read_bytes()
        if actual != expected:
            stale.append(name)
    if stale:
        raise ValueError(
            "演示页面与源码或实测记录不一致 "
            + "、".join(stale)
            + "。运行 .venv/bin/python scripts/check_showcase.py --out 新目录，核对差异后更新 docs。"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="在新目录生成对照文件，保留项目内原文件")
    args = parser.parse_args()
    try:
        verify(out=args.out)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print("已导出" if args.out else "已核对", len(BUILDERS), "个离线页面")
