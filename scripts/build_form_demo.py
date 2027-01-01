"""Package the measured form episodes and independent browser replays as an offline page."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path
from typing import Any

from form_replay import Scene, load
from form_results import ROOT, Split, compare, score, won
from showcase_page import render_experiment

from webpilot.eval.miniwob import TABLE_TASKS
from webpilot.eval.report import Trial

Data = dict[str, Any]


def run_data(row: Trial, scene: Scene | None) -> Data:
    usage = row.result.metrics.usage
    steps = []
    for item in row.trace:
        step: Data = {
            "tool": item.tool,
            "element": item.element,
            "value": item.value,
            "code": item.outcome,
            "tokens": item.tokens,
            "image": "vision" in item.channels,
        }
        if scene:
            step["id"] = scene.locator(item).target
            step["before"] = scene.before[item.index - 1]
        steps.append(step)
    return {
        "passed": won(row),
        "reward": int(won(row)) if row.result.check else None,
        "calls": usage.calls,
        "tokens": usage.tokens,
        "images": usage.images,
        "steps": steps,
    }


def study(split: Split) -> Data:
    results = compare(split)
    scenes = {
        name: load(report.trials, ROOT / f"{name}-{split}.jsonl")
        for name, report in results.items()
        if name != "original"
    }
    items: list[Data] = []
    for i, row in enumerate(results["paired"].trials):
        page = scenes["paired"][i]
        for current in scenes.values():
            if (current[i].rows, current[i].targets, current[i].button) != (
                page.rows,
                page.targets,
                page.button,
            ):
                raise ValueError(f"两次复查得到不同的页面 {row.key}")
        runs = {
            name: run_data(report.trials[i], scenes[name][i] if name in scenes else None)
            for name, report in results.items()
        }
        items.append(
            {
                "key": f"{split}/{row.seed}/{len(page.targets)}",
                "seed": row.seed,
                "task": row.case,
                "goal": row.result.goal,
                "rows": page.rows,
                "labels": [e.label for e in page.targets],
                "targets": [e.number for e in page.targets],
                "runs": runs,
            }
        )
    scores = {
        name: {
            task: asdict(score([row for row in report.trials if task == "all" or row.case == task]))
            for task in (*TABLE_TASKS, "all")
        }
        for name, report in results.items()
    }
    return {"items": items, "scores": scores}


def build() -> str:
    return render_experiment("forms", {"dev": study("dev"), "holdout": study("holdout")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="新建离线 HTML 文件")
    options = parser.parse_args()
    try:
        html = build()
        options.out.parent.mkdir(parents=True, exist_ok=True)
        with options.out.open("x", encoding="utf-8") as dest:
            dest.write(html)
    except (ValueError, OSError) as error:
        parser.error(str(error))
