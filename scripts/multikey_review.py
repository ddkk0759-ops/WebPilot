"""Audit all four multi-key runs, first observations and paired metrics offline."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from grid_cases import Split, digest
from grid_results import Protocol, Trial, success
from multikey_cases import Lookup, lookups
from multikey_inputs import Messages
from multikey_study import read, summarize

ROOT = Path(__file__).resolve().parents[1] / "reports/multikey-v9"
SOURCES = {
    "original": "aa7ad1281af52ae3cfaaea96e69d917b109142e20063d5a4ae415bc0accd9133",
    "paired": "b292df6b8e41be7f57050228546c65b6c0cda59abe8f3e7efe65b1d456efcfd4",
}
SYSTEM = "7bfad911a4fcdd98281246d031c34ddb144b4a08a3d9dda5d5e02fa11b65dfb5"


@dataclass(frozen=True)
class Run:
    spec: Protocol
    results: list[Trial]
    inputs: Messages


def load(split: Split, version: str) -> Run:
    stem = f"{version}-{split}"
    spec, records = read(ROOT / f"{stem}.jsonl")
    inputs = Messages.model_validate_json((ROOT / f"{stem}-inputs.json").read_bytes())
    if spec.split != split or SOURCES[version] != spec.source or digest(inputs.system) != SYSTEM:
        raise ValueError(f"版本、组别或系统消息与协议不符 {stem}")
    inputs.compare(spec, records)
    return Run(spec, records, inputs)


def check_hint(q: Lookup, old: str, new: str) -> bool:
    # Recreate the row from fixture coordinates, never by invoking the planner.
    if old == new:
        return False
    row = q.keys(q.row)
    row.update({name: q.value(q.row, i) for i, name in enumerate(q.subject.labels)})
    cells = json.dumps({h: row[h] for h in q.headers}, ensure_ascii=False)
    expected = (
        f"以下一行同时符合指定条件。要读的列是「{q.subject.labels[q.column]}」。"
        f"按表头配对的网页数据 {cells}。核对用户所问的列。"
        "只问单项原文时，finish 的 value 只抄对应格的内容。"
        "target 固定写 null，不能填行名、列名或编号。"
    )
    if new != old + "\n" + expected:
        raise ValueError(f"{q.name} 原始上下文、提示列或完整行不同")
    return True


def metrics(split: Split, run: Run) -> dict[str, Any]:
    totals = summarize(split, run.results)
    data = list(zip(lookups(split), run.results, strict=True))
    totals["first_tokens"] = sum(t.moves[0].usage.tokens for _, t in data)
    totals["input_tokens"] = sum(t.usage.input_tokens for _, t in data)
    totals["output_tokens"] = sum(t.usage.output_tokens for _, t in data)
    totals["by_filter_count"] = {
        str(keys): sum(success(t, q) for q, t in data if len(q.axes) == keys) for keys in (2, 3, 4)
    }
    totals["pages"] = [
        {
            "id": f"{split}-{s}-{v}",
            "passed": [q.side for q, t in data if (q.sheet, q.variant) == (s, v) and success(t, q)],
        }
        for s in range(4)
        for v in range(3)
    ]
    return totals


def compare(split: Split, old: Run, new: Run) -> dict[str, Any]:
    if (
        old.spec.split != split
        or old.spec.source != SOURCES["original"]
        or new.spec.source != SOURCES["paired"]
        or old.spec.model_copy(update={"source": new.spec.source}) != new.spec
    ):
        raise ValueError("比较条件不同")
    old.inputs.compare(old.spec, old.results)
    new.inputs.compare(new.spec, new.results)
    hinted = gained = lost = more = same = 0
    costs = {
        group: {"tasks": 0, "original": 0, "paired": 0, "higher": 0}
        for group in ("original_first_pass", "other")
    }
    for q, a, b, before, after in zip(
        lookups(split), old.results, new.results, old.inputs.items, new.inputs.items, strict=True
    ):
        if a.id != b.id or q.name != a.id or a.html != b.html or before.image != after.image:
            raise ValueError("页面、图像或题目错位")
        hinted += check_hint(q, before.context, after.context)
        gained += not success(a, q) and success(b, q)
        lost += success(a, q) and not success(b, q)
        more += b.usage.tokens > a.usage.tokens
        same += b.usage.tokens == a.usage.tokens
        group = "original_first_pass" if a.moves[0].outcome == "verified" else "other"
        costs[group]["tasks"] += 1
        costs[group]["original"] += a.usage.tokens
        costs[group]["paired"] += b.usage.tokens
        costs[group]["higher"] += b.usage.tokens > a.usage.tokens
    return {
        "browser": old.spec.browser,
        "original": metrics(split, old),
        "paired": metrics(split, new),
        "hints": hinted,
        "cost_by_original_outcome": costs,
        "gained": gained,
        "lost": lost,
        "higher_total_tokens": more,
        "equal_total_tokens": same,
    }


def review(split: Split) -> dict[str, Any]:
    return compare(split, load(split, "original"), load(split, "paired"))


def results() -> str:
    data = {"development": review("development"), "holdout": review("holdout")}
    if data["development"]["browser"] != data["holdout"]["browser"]:
        raise ValueError("两组浏览器版本不同")
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, help="在新文件中保存复算结果")
    args = cli.parse_args()
    try:
        contents = results()
        if args.out:
            with args.out.open("x", encoding="utf-8") as target:
                target.write(contents)
        elif (ROOT / "results.json").read_text("utf-8") != contents:
            raise ValueError("统计与原始运行记录不符")
        for name, comparison in json.loads(contents).items():
            print(
                name,
                "每页四题全部通过",
                comparison["original"]["complete_pages"],
                "→",
                comparison["paired"]["complete_pages"],
                "共 12 页",
            )
    except (OSError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
