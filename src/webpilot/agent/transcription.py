"""Match visible rows to input labels for explicit copy-and-submit tasks."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from webpilot.agent.recovery import safe_cell_text
from webpilot.models import Element, Observation

_SINGLE = re.compile(
    r"(?:Enter|Copy|Type) the value (?:of|for) (.{1,48}) into the (?:text field|textbox)"
    r" and (?:press|click) Submit[.!]?",
    re.I,
)
_EACH = re.compile(
    r"(?:Enter|Copy|Type) the (?:value that corresponds (?:with|to) each label"
    r"|corresponding value for each label) into the form and submit(?: when done)?[.!]?",
    re.I,
)


@dataclass(frozen=True, slots=True)
class Entry:
    field: Element
    label: str
    value: str


@dataclass(frozen=True, slots=True)
class Transcription:
    entries: tuple[Entry, ...]
    submit: Element

    def pending(self) -> Entry | None:
        return next((e for e in self.entries if e.field.value != e.value), None)

    def reminder(self) -> str:
        if next_entry := self.pending():
            data = json.dumps({next_entry.label: next_entry.value}, ensure_ascii=False)
            return (
                f"表格中的原文 {data}。文本框 [{next_entry.field.id}] 与这一行还不一致。"
                "用 fill 填入该值，保留拼写和空格。填后重新检查，暂勿提交。"
            )
        return (
            f"已回读 {len(self.entries)} 个文本框，全部与对应行相符。"
            f"不要重复填写。可点击 [{self.submit.id}] 提交。"
        )


def read_form_rows(text: str, count: int) -> dict[str, str]:
    """Only structured two-cell lines from the same fully rendered table."""
    lines = [line.split("\t") for line in text.splitlines() if "\t" in line]
    if len(lines) != count:
        return {}
    rows: dict[str, str] = {}
    for pair in lines:
        if len(pair) != 2:
            return {}
        key, value = pair
        if not all(s and s == s.strip() and safe_cell_text(s) for s in pair):
            return {}
        if key in rows:
            return {}
        rows[key] = value
    if len({k.casefold() for k in rows}) != len(rows):
        return {}
    return rows


def transcription(goal: str, obs: Observation) -> Transcription | None:
    """Use public evidence only. No environment names, seeds or expected answers."""
    if (
        not obs.form_rows
        or "dom" not in obs.channels
        or obs.modal
        or obs.truncated
        or any(e.sensitive or e.disabled or not e.visible for e in obs.elements)
    ):
        return None
    edits = [e for e in obs.elements if e.role == "textbox"]
    submit = [e for e in obs.elements if e.role == "button" and e.name == "Submit"]
    if not 1 <= len(edits) <= 6 or len(submit) != 1 or len(obs.elements) != len(edits) + 1:
        return None
    if len(edits) == 1 and (key := _SINGLE.fullmatch(goal.strip())):
        labels = [key[1]]
        if edits[0].name and edits[0].name.rstrip(":：") != labels[0]:
            return None
    elif _EACH.fullmatch(goal.strip()):
        labels = [field.name.rstrip(":：").strip() for field in edits]
        if len(set(labels)) != len(labels):
            return None
    else:
        return None
    rows = read_form_rows(obs.text, obs.form_rows)
    if any(label not in rows for label in labels):
        return None
    entries = tuple(Entry(e, name, rows[name]) for e, name in zip(edits, labels, strict=True))
    return Transcription(entries, submit[0])
