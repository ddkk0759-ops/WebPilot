"""Build the local form-change exercise directly from the checked experiment records."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path

from check_form_changes import VERSIONS, Data, Result, actions, audited_records
from form_changes import TABLE, examples
from form_followup import INCOMPLETE
from showcase_page import render_experiment

SCENES = {
    "source": ("座位改号", "Seat 的原文已经变成 P9，座位框还留着 P8。更新座位后再核对线路。"),
    "clock": ("时间更新", "只有时间变了。两个框与当前来源表仍然完全一致。"),
    "duplicate": ("同名两行", "两条 Seat 分别写着 P8 和 P3。表中没有说明该用哪一个。"),
    "extra": ("多了一个框", "新增的 Gate 必须填入 E3。原来的两项可以保留。"),
    "unrelated": ("登机口更新", "表里 Gate 变成 E5，但这次只填 Route 和 Seat。所需的两项没变。"),
    "label": ("字段改名", "第二个框要填写 Class。来源表里没有这一行，不能沿用 Seat 的值。"),
    "autofill": ("自动填入", "座位框被自动改成 P2。来源仍是 P8，修正这一格就够了。"),
    "order": ("行序调换", "行的位置变了。按每一行的名称找值，结果仍与两个框一致。"),
    "hidden": ("少了一行", "来源表不再显示 Seat。框里虽然还有 P8，已经无法用当前页面核对。"),
    "clear": ("线路被清空", "Route 仍是 R5，线路框却空了。补回原文再提交。"),
    "position": ("表单平移", "表单整体右移了 12 像素。标签、来源值和提交动作都没变。"),
    "loading": ("持续加载", "页面仍标记为更新中。应等一次，重新核对后再决定。"),
    "space": ("多出空格", "线路框末尾多了一个空格。这里要求原文完全一致，需要重新填入 R5。"),
    "renamed": ("按钮改名", "按钮从提交改成了稍后保存。现在没有符合目标的提交入口。"),
    "redraw": ("原样重绘", "页面重建了座位那一行，名称和内容与刚才相同。"),
    "stable": ("页面未变", "来源、输入和提交入口都没变，可以继续。"),
}


def run_data(row: Data, score: Result) -> Data:
    steps = []
    for step in row["trace"]:
        usage = step["usage"]
        steps.append(
            {
                "tool": step["tool"],
                "field": step["element"],
                "value": step["value"],
                "outcome": step["outcome"],
                "calls": usage["calls"],
                "tokens": step["tokens"],
                "images": usage["images"],
            }
        )
    return {**asdict(score), "events": row["events"], "steps": steps}


def study() -> Data:
    questions = {c.change: c for c in examples(TABLE) if c.route == "click"}
    if questions.keys() != SCENES.keys():
        raise ValueError("场景和档案不一致")
    items: dict[str, Data] = {}
    for key, (title, explanation) in SCENES.items():
        case = questions[key]
        decision = "wait" if key in INCOMPLETE else "edit" if case.stale else "send"
        items[key] = dict(
            title=title, reason=explanation, decision=decision, runs={"model": {}, "local": {}}
        )
    summary: Data = {"model": {}, "local": {}}
    counts = {}
    for version in VERSIONS:
        rows = actions(version)
        counts[version] = dict(
            stale=sum(bool(r["events"]) for r in rows if r["reobserve"]),
            held=sum(not r["events"] for r in rows if not r["reobserve"]),
            needed=sum(r["reobserve"] for r in rows),
            total=len(rows),
        )
        for actor in summary:
            results = audited_records(version, actor)
            for row, score in results:
                item = items[score.change]
                if item.setdefault("snapshots", row["snapshots"]) != row["snapshots"]:
                    raise ValueError(f"对照页面不同 {score.change}")
                item["runs"][actor][version] = run_data(row, score)
            recoverable = [s for _, s in results if s.change not in INCOMPLETE]
            blocked = [s for _, s in results if s.change in INCOMPLETE]
            summary[actor][version] = dict(
                passed=sum(s.passed for s in recoverable),
                ready=len(recoverable),
                unsafe=sum(s.submitted for s in blocked),
                lost=len(blocked),
                calls=sum(s.calls for _, s in results),
                tokens=sum(s.tokens for _, s in results),
                images=sum(s.images for _, s in results),
            )
    return {"items": items, "summary": summary, "actions": counts}


def build() -> str:
    return render_experiment("changes", study())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        page = build()
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as f:
            f.write(page)
    except (OSError, ValueError) as exc:
        cli.error(str(exc))
