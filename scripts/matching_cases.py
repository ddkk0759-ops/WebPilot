"""Offline, deterministic fixtures for conjunctions, ambiguity and missing rows."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from html import escape
from typing import Literal

Outcome = Literal["accept", "reject", "clarify", "unknown"]
Pair = tuple[str, str]
Row = tuple[str, str, str, str]


@dataclass(frozen=True)
class Topic:
    tag: str
    headings: Row
    primary: tuple[str, str, str]
    secondary: tuple[str, str, str]
    extra: Pair
    values: tuple[str, str, str, str, str, str]


TOPICS = (
    Topic(
        "bus",
        ("站点", "方向", "日期", "末班车"),
        ("西门", "东门", "北门"),
        ("去程", "返程", "环线"),
        ("工作日", "周六"),
        ("22:10", "21:40", "21:05", "22:15", "20:35", "23:00"),
    ),
    Topic(
        "books",
        ("书名", "分馆", "版本", "索书号"),
        ("心湖", "新湖", "星港"),
        ("南馆", "北馆", "西馆"),
        ("初版", "修订版"),
        ("X-071", "X-017", "M-156", "M-165", "Y-336", "X-077"),
    ),
    Topic(
        "classes",
        ("校区", "班次", "学期", "教室"),
        ("清溪", "青溪", "林溪"),
        ("早班", "晚班", "午班"),
        ("春季", "秋季"),
        ("A 203", "A 302", "B 303", "A 202", "B 222", "B 332"),
    ),
    Topic(
        "stock",
        ("门店", "渠道", "规格", "库存"),
        ("城南", "城北", "城西"),
        ("线下", "网店", "团购"),
        ("大号", "小号"),
        ("176", "167", "131", "113", "170", "175"),
    ),
)


@dataclass(frozen=True)
class Example:
    id: str
    html: str
    goal: str
    field: str
    conditions: tuple[Pair, ...]
    proposal: str
    expected: Outcome
    ask: str | None
    position: tuple[int, int] | None
    change: str | None

    @property
    def options(self) -> list[str]:
        args = ["--verify-field", self.field]
        for column, value in self.conditions:
            args += ["--where", f"{column}={value}"]
        return args


def examples() -> list[Example]:
    result: list[Example] = []
    for topic in TOPICS:
        for layout in (0, 1):
            result.extend(group(topic, layout))
    return result


def group(t: Topic, layout: int) -> list[Example]:
    """Vary row/column order independently of the requested condition order."""
    result = []
    a, b, c, field = t.headings
    x, y, z = t.primary
    left, right, other = t.secondary
    first, second = t.extra
    v = t.values
    base: list[Row] = [
        (x, left, first, v[0]),
        (x, right, first, v[1]),
        (y, left, first, v[2]),
        (y, right, first, v[3]),
        (z, other, first, v[4]),
    ]
    order = (3, 1, 0, 2) if layout else (0, 1, 2, 3)

    def make(
        key: str,
        conditions: tuple[Pair, ...],
        value: str,
        outcome: Outcome,
        *,
        ask: str | None = None,
        add: Row | None = None,
        answer: int | None = None,
        change: str | None = None,
        shift: bool = False,
    ) -> None:
        rows = [*base, add] if add else base.copy()
        indices = list(range(len(rows)))
        if layout:
            indices.reverse()
        headers = "".join(f"<th scope=col>{escape(t.headings[i])}</th>" for i in order)
        body = ""
        for r in indices:
            cells = []
            for col in order:
                ident = ' id="change"' if r == 0 and col == 1 else ""
                content = escape(rows[r][col])
                if layout:
                    content = f"<span>{content}</span>"
                tag = "th" if col == 0 else "td"
                scope = " scope=row" if col == 0 else ""
                cells.append(f"<{tag}{scope}{ident}>{content}</{tag}>")
            body += "<tr>" + "".join(cells) + "</tr>"
        altered = "#change{position:relative;left:10px}" if shift else ""
        html = (
            '<!doctype html><html lang="zh"><meta charset="utf-8"><title>资料查询</title>'
            "<style>table{width:700px;font:18px/1.5 sans-serif}td,th{text-align:center;"
            "padding:6px;border:1px solid #bac7da;color:#102142}" + altered + "</style>"
            f"<table><thead><tr>{headers}</tr></thead><tbody>{body}</tbody></table></html>"
        )
        request = "、".join(f"{label}为{term}" for label, term in conditions)
        goal = f"查{request}的{field}，只给出原文。"
        position = (indices.index(answer) + 2, order.index(3) + 1) if answer is not None else None
        result.append(
            Example(
                f"{t.tag}-{layout}-{key}",
                html,
                goal,
                field,
                conditions,
                value,
                outcome,
                ask,
                position,
                change,
            )
        )

    primary, secondary = (a, x), (b, left)
    both = (primary, secondary)
    unique = (a, z)
    extra = (x, left, second, v[5])
    make("single", (unique,), v[4], "accept", answer=4)
    make("ask", (primary,), v[0], "clarify", ask=b)
    make("complete", both, v[0], "accept", answer=0)
    make("alternative", (primary, (b, right)), v[1], "accept", answer=1)
    make("reverse", both[::-1], v[0], "accept", answer=0)
    make("same-first", both, v[1], "reject")
    make("same-second", both, v[2], "reject")
    make("conflict", (primary, (b, other)), v[4], "unknown")
    make("absent", ((b, "未列出"), unique), v[4], "unknown")
    make("ask-extra", both, v[0], "clarify", add=extra, ask=c)
    make("complete-extra", (*both, (c, second)), v[5], "accept", add=extra, answer=5)
    make("still-ambiguous", both, v[0], "unknown", add=(x, left, first, v[5]))
    make("changing", both, v[0], "unknown", change=right)
    make("misaligned", both, v[0], "unknown", shift=True)
    return result


def manifest() -> str:
    data = json.dumps([asdict(case) for case in examples()], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()
