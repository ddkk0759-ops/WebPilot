"""Build an offline comparison of all paired questions in the held-out grid study."""

from __future__ import annotations

import argparse
import base64
import re
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from field_report import embedded_evidence
from grid_cases import Question, Split, Start, digest, questions
from grid_inputs import Inputs
from grid_results import Protocol, Trial, contains_extra, read, success, summarize

from webpilot.web.reliability import script_hash

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "scripts" / "showcase"
DATA = ROOT / "reports" / "grid-v6"
ASSETS = ROOT / "src" / "webpilot" / "web" / "static"
ORIGINAL = "b2319b38853c336b1a54dd1fb0df24f39b2d095fa41802c828fdf5d9d74e56b2"
UPDATED = "619e2c9c6f7359edcc0e892a9c1f199d2e0e50479e02ca17c9bd152c3f985cbe"
# The experiment kept hashes of user context and images, not the system string.
# Lock those two fixed messages separately against the corresponding source trees.
INSTRUCTIONS = (
    "543efcf69dd153b27f88b5799b0e44afa9154c15b5d8475f57d4246d20e5cf05",
    "7bfad911a4fcdd98281246d031c34ddb144b4a08a3d9dda5d5e02fa11b65dfb5",
)
STARTS: tuple[Start, Start] = ("live", "neighbor")
Data = dict[str, Any]


def sheet(first: Question, second: Question) -> Data:
    """Read the exact generated table, including every column and distractor row."""
    html = first.render()
    if html != second.render() or (first.answer, first.neighbor) != (
        second.neighbor,
        second.answer,
    ):
        raise ValueError("同页的两道题不再配对")
    headers: list[str] = []
    groups = []
    for markup in re.findall(r"<table>.*?</table>", html, re.S):
        table = ElementTree.fromstring(markup)
        labels = [cell.text or "" for cell in table.findall("thead/tr/th")]
        if (headers and headers != labels) or len(labels) != len(set(labels)):
            raise ValueError("表头不一致")
        headers = labels
        rows = [["".join(cell.itertext()) for cell in row] for row in table.findall("tbody/tr")]
        if any(len(row) != len(headers) for row in rows):
            raise ValueError("数据行长度不一致")
        groups.append({"caption": table.findtext("caption", ""), "rows": rows})
    key = headers.index(first.subject.identity)
    column = headers.index(first.subject.labels[first.column])
    return {
        "title": first.subject.title,
        "groups": groups,
        "headers": headers,
        "key": key,
        "column": column,
    }


def render_trial(q: Question, row: Trial, position: tuple[int, int, int]) -> Data:
    # Only public fixture proposals, outcome codes and costs are needed here.
    # No raw model responses, screenshots, notes or non-fixture pages.
    passed = success(row, q)
    if passed and row.moves[-1].position != position:
        raise ValueError(f"定位与浏览器记录不一致，{q.name}")
    return {
        "pass": passed,
        "status": row.status,
        "calls": row.usage.calls,
        "tokens": row.usage.tokens,
        "images": row.usage.images,
        "steps": [
            {
                "tool": m.action.tool if m.action else "",
                "target": m.action.target if m.action else None,
                "value": m.proposal or "",
                "code": m.outcome,
                "extra": contains_extra(m.proposal, q),
                "images": m.usage.images,
            }
            for m in row.moves[int(row.start == "neighbor") :]
        ],
    }


def compare(
    split: Split, before: list[Trial], after: list[Trial], inputs: tuple[Inputs, Inputs]
) -> Data:
    if tuple(digest(entry.system) for entry in inputs) != INSTRUCTIONS:
        raise ValueError("固定提示与原版或新版源码不符")
    pair = [{(r.id, r.start): r for r in rows} for rows in (before, after)]
    first = [{(m.id, m.start): m for m in entry.items} for entry in inputs]
    batch = questions(split)
    half = len(batch) // 2
    pages = []
    for left, right in zip(batch[:half], batch[half:], strict=True):
        page = sheet(left, right)
        tasks = []
        for q in (left, right):
            name = q.subject.names[q.row]
            positions = [
                (g, i, page["column"] + 1)
                for g, group in enumerate(page["groups"], start=1)
                for i, values in enumerate(group["rows"], start=2)
                if values[page["key"]] == name
            ]
            if len(positions) != 1:
                raise ValueError("展示页找不到唯一匹配行")
            pos = positions[0]
            value = page["groups"][pos[0] - 1]["rows"][pos[1] - 2][pos[2] - 1]
            if value != q.answer:
                raise ValueError("生成表格与出题器的标准值不一致")
            task: Data = {
                "id": q.name,
                "name": name,
                "goal": q.goal,
                "answer": q.answer,
                "wrong": q.neighbor,
                "position": pos,
            }
            for start in STARTS:
                key = (q.name, start)
                task[start] = [
                    {
                        **render_trial(q, records[key], pos),
                        "context": texts[key].context,
                        "withImage": bool(texts[key].image),
                    }
                    for records, texts in zip(pair, first, strict=True)
                ]
            tasks.append(task)
        pages.append({**page, "tasks": tasks})
    summary = [summarize(split, rows) for rows in (before, after)]
    return {"pages": pages, "scores": summary, "systems": [i.system for i in inputs]}


def check_pair(one: Protocol, two: Protocol) -> None:
    if (
        one.split != "holdout"
        or one.source != ORIGINAL
        or two.source != UPDATED
        or one.model_copy(update={"source": two.source}) != two
    ):
        raise ValueError("需要同一题组和浏览器下的两个已核对版本")


def render(data: Data) -> str:
    script = (SOURCE / "grid.js").read_text("utf-8")
    if "</script" in script.lower():
        raise ValueError("不可内嵌的脚本")
    template = (SOURCE / "grid.html").read_text("utf-8")
    logo = base64.b64encode((ASSETS / "mark.svg").read_bytes()).decode("ascii")
    for key, content in {
        "MARK": "data:image/svg+xml;base64," + logo,
        "HASH": script_hash(script.encode()),
        "CSS": (SOURCE / "grid.css").read_text("utf-8"),
        "SCRIPT": script,
        "DATA": embedded_evidence(data),
    }.items():
        marker = f"%%{key}%%"
        if marker not in template:
            raise ValueError(f"模板缺少 {key}")
        template = template.replace(marker, content)
    return template


def build() -> str:
    one, before = read(DATA / "baseline-holdout.jsonl")
    two, after = read(DATA / "updated-holdout.jsonl")
    check_pair(one, two)
    original = Inputs.model_validate_json((DATA / "baseline-inputs.json").read_bytes())
    updated = Inputs.model_validate_json((DATA / "updated-inputs.json").read_bytes())
    original.match(one, before)
    updated.match(two, after)
    return render(compare("holdout", before, after, (original, updated)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        page = build()
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as out:
            out.write(page)
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
