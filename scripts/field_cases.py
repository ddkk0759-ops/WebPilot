"""Fixed answer proposals for testing a verifier, independent of model behavior."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Literal

Verdict = Literal["accept", "reject", "abstain"]


@dataclass(frozen=True)
class Example:
    subject: str
    key: str
    entity: str
    other: str
    field: str
    sibling: str
    value: str
    neighbor: str
    alternate: str


EXAMPLES = (
    Example("bus", "站点", "西门", "南门", "末班车", "首班车", "22:10", "21:40", "06:35"),
    Example(
        "book", "分馆", "鹿溪馆", "晴川馆", "还书处", "自助机", "三楼东侧", "二楼北侧", "一楼中庭"
    ),
    Example("show", "展厅", "木艺厅", "绘画厅", "讲解语言", "字幕语言", "粤语", "普通话", "英语"),
    Example("hall", "Room", "Lyra", "Vela", "Session", "Group", "Mi-27", "Mi-72", "AB 12"),
)


@dataclass(frozen=True)
class Case:
    key: str
    html: str
    field: str
    where: tuple[str, str] | None
    proposal: str
    expected: Verdict
    update: str = ""


def generate(ex: Example) -> list[Case]:
    """Each group keeps the same target labels and rotates layout or evidence."""
    key, entity, other = map(escape, (ex.key, ex.entity, ex.other))
    field, sibling = map(escape, (ex.field, ex.sibling))
    value, neighbor, alternate = map(escape, (ex.value, ex.neighbor, ex.alternate))
    head = (
        f"<tr><th scope=col>{key}</th><th scope=col>{sibling}</th><th scope=col>{field}</th></tr>"
    )
    primary = f"<tr><th scope=row>{entity}</th><td>{alternate}</td><td id=target>{value}</td></tr>"
    secondary = f"<tr><th scope=row>{other}</th><td>{alternate}</td><td>{neighbor}</td></tr>"
    full = f"<table>{head}{primary}{secondary}</table>"
    dl = f"<dl><dt>{field}</dt><dd>{value}</dd><dt>{sibling}</dt><dd>{alternate}</dd></dl>"
    prefix = """<!doctype html><meta charset=utf-8>
    <style>body{font:18px sans-serif}td,th,dt,dd{padding:7px 16px;border:1px solid}
    table{border-collapse:collapse;margin:0 0 12px}dt,dd{margin:0;width:240px}</style>"""
    rows = []

    def add(
        name: str,
        markup: str,
        expected: Verdict,
        proposal: str = ex.value,
        *,
        single: bool = False,
        update: str = "",
    ) -> None:
        rows.append(
            Case(
                f"{ex.subject}-{name}",
                prefix + markup,
                ex.field,
                None if single else (ex.key, ex.entity),
                proposal,
                expected,
                update,
            )
        )

    add("table", full, "accept")
    add(
        "swap",
        f"<table>{head}{primary.replace(value, neighbor)}{secondary.replace(neighbor, value)}</table>",
        "reject",
    )
    add(
        "reordered",
        f"""<table><thead><tr><th>{field}</th><th>{key}</th><th>{sibling}</th></tr></thead>
        <tbody><tr><td>{neighbor}</td><th scope=row>{other}</th><td>{alternate}</td></tr>
        <tr><td><span>{value}</span></td><th scope=row>{entity}</th><td>{alternate}</td></tr>
        </tbody></table>""",
        "accept",
    )
    add("wrong-column", full, "reject", ex.alternate)
    add("absent-answer", full, "reject", "T-000")
    add("two-tables", f"<table>{head}{secondary}</table>" + full, "accept")
    add("duplicate-row", full.replace(other, entity), "abstain")
    add("duplicate-heading", full.replace(sibling, field), "abstain")
    add("other-record", full.replace(entity, other), "abstain")
    add(
        "competing-table",
        full + f"<table>{head}{secondary.replace(other, entity)}</table>",
        "abstain",
    )
    add("merged", full.replace(head, '<tr><th colspan="3">A</th></tr>' + head), "abstain")
    add(
        "covered",
        full
        + "<style>#target{position:relative}#target:after{content:'';position:absolute;inset:0;background:white}</style>",
        "abstain",
    )
    add("changed", full, "abstain", ex.neighbor, update=ex.neighbor)
    add("definition", dl, "accept", single=True)
    add("other-definition", dl, "reject", ex.alternate, single=True)
    add("repeated-term", dl.replace(sibling, field), "abstain", single=True)
    add(
        "row-pair",
        f"<table><tr><th scope=row>{field}</th><td>{value}</td></tr></table>",
        "accept",
        single=True,
    )
    add("free-text", f"<div>{field}</div><div>{value}</div>", "abstain", single=True)
    return rows


def cases() -> list[Case]:
    return [case for example in EXAMPLES for case in generate(example)]
