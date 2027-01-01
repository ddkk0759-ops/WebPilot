"""Recover row boundaries from two current readings and a measured table shape."""

from __future__ import annotations

import json
import re

from webpilot.agent.recovery import safe_cell_text
from webpilot.models import Observation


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


def _mentions(goal: str, term: str) -> bool:
    # A day number or a fragment of a longer alphanumeric code is not a key.
    if not 2 <= len(term) <= 32 or term not in goal or not any(c.isalpha() for c in term):
        return False
    if term.isascii():
        return bool(re.search(r"(?<![A-Za-z0-9_-])" + re.escape(term) + r"(?![A-Za-z0-9_-])", goal))
    return True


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
    matches = [
        (label, row)
        for row in _paired_rows(obs)
        for label, text in row.items()
        if _mentions(goal, text)
    ]
    if len(matches) != 1:
        return ""
    identity, selected = matches[0]
    if sum(_mentions(goal, label) for label in selected if label != identity) != 1:
        return ""
    if not all(safe_cell_text(value) for pair in selected.items() for value in pair):
        return ""
    row = json.dumps(selected, ensure_ascii=False)
    return (
        "问题提到的名称出现在以下一行。按表头配对的网页数据 "
        + row
        + "。核对用户所问的列。只问单项原文时，finish 的 value 只抄对应格的内容。"
        "target 固定写 null，不能填行名、列名或编号。"
    )
