"""Make the V9 model attempts and V10 structured queries explorable on the same tables."""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from grid_cases import Split
from grid_results import Trial, success
from multikey_cases import Lookup, lookups
from multikey_review import ROOT, compare, load
from showcase_page import render_experiment
from table_lookup_study import Record, Study, verify

from webpilot.browser.lookup import render_table

NAMES = {
    "holdout": ("workshop", "library", "concert", "market"),
    "development": ("shuttle", "storage", "delivery", "campus"),
}
DATA = ROOT.parent / "table-v10" / "observations.json"
Item = dict[str, Any]


def table_id(q: Lookup) -> str:
    return f"{NAMES[q.split][q.sheet]}/{len(q.axes)}"


def values(q: Lookup) -> list[list[str]]:
    rows = []
    for index in q.order:
        cells = q.keys(index)
        cells.update({label: q.value(index, i) for i, label in enumerate(q.subject.labels)})
        rows.append([cells[h] for h in q.headers])
    return rows


def csv_example(q: Lookup) -> str:
    # These files are also usable with the CLI. Only allow inert fixture strings
    # without shell metacharacters or spreadsheet formula prefixes.
    matrix = [q.headers, *values(q)]
    if any(not re.fullmatch(r"[\w][\w :.-]*", c) for row in matrix for c in row):
        raise ValueError("示例文件含不适合导出的字符")
    target = io.StringIO(newline="")
    csv.writer(target).writerows(matrix)
    text = target.getvalue()
    render_table(text)
    return text


def attempt(q: Lookup, trial: Trial) -> Item:
    return {
        "answers": [m.proposal for m in trial.moves],
        "passed": success(trial, q),
        "calls": trial.usage.calls,
        "tokens": trial.usage.tokens,
    }


def details(number: int, record: Record) -> Item:
    read = record.result
    proof = read.check.field_evidence
    hint = read.check.field_clarification
    extra = record.followup.check.field_evidence if record.followup else None
    return {
        "number": number,
        "field": record.query.name,
        "filters": {c.column: c.value for c in record.query.conditions},
        "kind": record.kind,
        "answer": read.answer,
        "position": [proof.row, proof.column] if proof else None,
        "matches": read.ambiguous_rows or int(bool(read.answer)),
        "hint": hint.name if hint else None,
        "reply": extra.conditions[-1].value if extra else None,
        "after": record.followup.answer if record.followup else None,
    }


def collect() -> Item:
    archive = Study.model_validate_json(DATA.read_bytes())
    totals = verify(archive)
    records: dict[str, list[Item]] = {row.task: [] for row in archive.results}
    for i, row in enumerate(archive.results, 1):
        records[row.task].append(details(i, row))
    pages: dict[str, Item] = {}
    summary: dict[str, Item] = {}
    splits: tuple[Split, ...] = ("holdout", "development")
    for split in splits:
        old, new = load(split, "original"), load(split, "paired")
        scores = compare(split, old, new)
        summary[split] = {
            key: {
                number: scores[key][number]
                for number in ("complete_pages", "passed", "tokens", "calls")
            }
            for key in ("original", "paired")
        }
        summary[split]["higher"] = scores["higher_total_tokens"]
        for q, before, after in zip(lookups(split), old.results, new.results, strict=True):
            key = table_id(q)
            if key not in pages:
                pages[key] = {
                    "key": key,
                    "split": split,
                    "title": q.subject.title,
                    "headers": q.headers,
                    "rows": values(q),
                    "csv": csv_example(q),
                    "cases": {},
                    "records": [],
                }
            page = pages[key]
            if page["rows"] != values(q) or page["headers"] != q.headers:
                raise ValueError("同一张表中的条件题没有对齐")
            page["records"].extend(records[q.name])
            page["cases"][q.side] = {
                "id": q.name,
                "goal": q.goal,
                "field": q.subject.labels[q.column],
                "filters": q.keys(q.row),
                "original": attempt(q, before),
                "paired": attempt(q, after),
            }
    if len(pages) != 24 or sum(len(p["records"]) for p in pages.values()) != 432:
        raise ValueError("页面或查询数量不符")
    return {"pages": pages, "scores": summary, "totals": dict(totals)}


def build() -> str:
    return render_experiment("lookup", collect())
