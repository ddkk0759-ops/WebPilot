"""Recover row boundaries from two current readings and a measured table shape."""

from __future__ import annotations

import json
import re

from webpilot.agent.recovery import safe_cell_text
from webpilot.models import FieldQuery, Observation


def static_table(obs: Observation) -> bool:
    if (
        obs.elements
        or obs.unnumbered
        or obs.modal
        or obs.truncated
        or obs.scroll_y
        or not 0 < obs.document_height <= obs.height
        or len(obs.tabs) > 1
        or not {"dom", "ax"}.issubset(obs.channels)
        or not obs.text
        or "columnheader: " not in obs.ax
    ):
        return False
    # Look for adjacent column headers and a data cell. A role name mentioned
    # in prose, or a table whose headings have changed, is not sufficient.
    headers: list[str] = []
    for line in obs.ax.splitlines():
        if line.startswith("columnheader: "):
            headers.append(line.removeprefix("columnheader: "))
        elif line.startswith("rowheader: "):
            continue
        elif line.startswith("cell: ") and len(headers) >= 2:
            return " ".join(headers) in obs.text.splitlines()
        else:
            headers.clear()
    return False


def _paired_rows(obs: Observation) -> list[dict[str, str]]:
    # Shapes come from the rendered HTML. The roles come from a separate AX
    # snapshot. Require the full run of rows, in order, in the visible DOM text.
    cells = [
        (role, text)
        for line in obs.ax.splitlines()
        for role, _, text in [line.partition(": ")]
        if role in {"columnheader", "rowheader", "cell"}
    ]
    size = sum(shape.rows * shape.columns for shape in obs.grid_shapes)
    if not 0 < size <= 128 or size != len(cells):
        return []
    result = []
    lines = obs.text.splitlines()
    offset = 0
    for shape in obs.grid_shapes:
        width = shape.columns
        labels = [text for _, text in cells[:width]]
        if len(set(labels)) != width or any(role != "columnheader" for role, _ in cells[:width]):
            return []
        group = [" ".join(labels)]
        for i in range(1, shape.rows):
            row = cells[i * width : (i + 1) * width]
            if any(role == "columnheader" for role, _ in row):
                return []
            values = [text for _, text in row]
            group.append(" ".join(values))
            result.append(dict(zip(labels, values, strict=True)))
        if group[0] not in lines[offset:]:
            return []
        offset = lines.index(group[0], offset)
        if lines[offset : offset + len(group)] != group:
            return []
        offset += len(group)
        cells = cells[shape.rows * width :]
    return result


def lookup_cell(obs: Observation, query: FieldQuery) -> tuple[str | None, int]:
    """Resolve a structured user request without reading the DOM verifier's sample.

    Only the dedicated table command supplies the column names here. Model
    prompts must continue to use row_hint with just the goal and observation.
    """
    if not query.conditions or len(obs.grid_shapes) != 1 or not static_table(obs):
        return None, 0
    matches = [
        row
        for row in _paired_rows(obs)
        if query.name in row
        and all(row.get(item.column) == item.value for item in query.conditions)
    ]
    if len(matches) != 1:
        return None, len(matches)
    value = matches[0][query.name]
    return (value if safe_cell_text(value) else None), 1


def _mentions(goal: str, term: str) -> bool:
    # A day number or a fragment of a longer alphanumeric code is not a key.
    if not 2 <= len(term) <= 32 or term not in goal or not any(c.isalpha() for c in term):
        return False
    if term.isascii():
        return bool(re.search(r"(?<![A-Za-z0-9_-])" + re.escape(term) + r"(?![A-Za-z0-9_-])", goal))
    return True


# Emphasize a row only for a literal lookup. Leave negations, comparisons,
# unknown filters and other free-form questions to the ordinary page context.
_QUOTES = {'"': '"', "'": "'", "“": "”", "「": "」", "『": "』"}
_BINDING = r"""\s*(?:(?:等于|[=＝:：]|[为是](?!\s*(?:多少|什么|哪|几|[?？])))\s*|(?=["'“「『]))"""
_END_VALUE = re.compile(r"\s*(?:$|[，,；;、。./?？]|的|对应|并且|且|和|这一行|这条记录)")
_LOOKUP_PHRASES = re.compile(
    r"""[\s，,；;、。./?？“”「」『』"']+|条件(?:是|为|如下|[:：])?|筛选|对应|查找|查询|查看|"""
    r"请|帮我|我想|我要|想要|知道|表格|表中|表里|表上|这一|这个|这条|记录|单元格|内容|"
    r"字段|数据|原文|原样|直接|回答|回复|返回|告诉我|给我|给出|抄录|抄写|一下|"
    r"并且|多少|什么|几点|哪个|哪里|哪一|仅|只|需|要|查|看|找|抄|给|读|取|按|列|行|项|格|"
    r"的|值|是|为|且|和|呢|吗"
)
_NAME_START = re.compile(
    r"""(?:^|[，,；;。"'“「『]|查询|查找|查看|一下|看下|抄录|告诉我|给我|关于|查|看|找|抄|是|问)\s*$"""
)
_NAME_END = re.compile(r"""\s*(?:$|[，,；;。?？"'”」』]|的|对应|这一|这条|这项|这行)""")


def _literal(text: str, values: set[str]) -> tuple[str, int] | None:
    """Consume a whole cell, never a prefix such as 西门 in 西门口."""
    quote = text[:1] if text[:1] in _QUOTES else ""
    matches = []
    for value in values:
        token = quote + value + _QUOTES.get(quote, "")
        if text.startswith(token) and _END_VALUE.match(text, len(token)):
            matches.append((value, len(token)))
    return matches[0] if len(matches) == 1 else None


def _filtered_row(
    goal: str, rows: list[dict[str, str]], bindings: list[re.Match[str]]
) -> tuple[dict[str, str], str] | None:
    # Parse labels independently, then intersect within each row. Values can
    # occur in several columns and the same name can occur on several rows.
    if len(bindings) > 4 or any(row.keys() != rows[0].keys() for row in rows):
        return None
    offset = 0
    rest = []
    filters: dict[str, str] = {}
    for match in bindings:
        label = match[1]
        if match.start() < offset or label in filters:
            return None
        pair = _literal(goal[match.end() :], {row[label] for row in rows})
        if not pair:
            return None
        rest.append(goal[offset : match.start()])
        filters[label], length = pair
        offset = match.end() + length
    rest.append(goal[offset:])
    query = " ".join(rest)
    targets = [label for label in rows[0] if _mentions(query, label)]
    if len(targets) != 1 or targets[0] in filters:
        return None
    target = targets[0]
    if _LOOKUP_PHRASES.sub("", query.replace(target, " ", 1)):
        return None
    selected = [row for row in rows if filters.items() <= row.items()]
    if len(selected) != 1:
        return None
    return selected[0], target


def _single_row(goal: str, rows: list[dict[str, str]]) -> dict[str, str] | None:
    matches = [(label, row) for row in rows for label, text in row.items() if _mentions(goal, text)]
    if len(matches) != 1:
        return None
    identity, selected = matches[0]
    # A unique substring can describe a different entity, even if the longer
    # name is entirely absent from the page (e.g. West versus Old West).
    left, _, right = goal.partition(selected[identity])
    if not _NAME_START.search(left) or not _NAME_END.match(right):
        return None
    if sum(_mentions(goal, label) for label in selected if label != identity) != 1:
        return None
    return selected


def row_hint(goal: str, obs: Observation) -> str:
    """Pair all columns in one explicitly mentioned row. Do not pick an answer."""
    if (
        not obs.grid_shapes
        or not static_table(obs)
        or re.search(
            r"排除|不是|以外|除了|除去|忽略|不要查|不要选|点击|提交|修改|登录|加购|比较|多个|所有|分别",
            goal,
        )
    ):
        return ""
    rows = _paired_rows(obs)
    if not rows:
        return ""
    names = {label for row in rows for label in row if label and label in goal}
    pattern = "|".join(re.escape(label) for label in sorted(names, key=len, reverse=True))
    bindings = list(re.finditer(f"({pattern})" + _BINDING, goal)) if pattern else []
    if bindings:
        result = _filtered_row(goal, rows, bindings)
        if not result:
            return ""
        selected, target = result
        intro = f"以下一行同时符合指定条件。要读的列是「{target}」。"
    else:
        match = _single_row(goal, rows)
        if not match:
            return ""
        selected = match
        intro = "问题提到的名称出现在以下一行。"
    if not all(safe_cell_text(value) for pair in selected.items() for value in pair):
        return ""
    row = json.dumps(selected, ensure_ascii=False)
    return (
        intro
        + "按表头配对的网页数据 "
        + row
        + "。核对用户所问的列。只问单项原文时，finish 的 value 只抄对应格的内容。"
        "target 固定写 null，不能填行名、列名或编号。"
    )
