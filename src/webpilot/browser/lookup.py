"""One explicit cell from a static table. No planner, navigation actions or history."""

from __future__ import annotations

import csv
import io
import unicodedata
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Literal

from playwright.async_api import Browser, Error, Page
from pydantic import Field, model_validator

from webpilot.agent.tables import lookup_cell
from webpilot.browser.fields import UNAVAILABLE, FieldProbe, unsure
from webpilot.browser.network import Network
from webpilot.browser.perception import PageChanged, read_observation
from webpilot.browser.session import network_context
from webpilot.models import Check, FieldQuery, Mode, Observation, Schema

LIMIT = 64 * 1024
SAMPLE = """站点,方向,日期,首班车,末班车
西门,返程,周六,07:20,18:00
西门口,返程,周六,07:25,18:20
西门口,去程,周六,07:30,18:45
西门口,返程,周日,07:35,18:05
西门口,去程,周日,07:40,18:50
"""


class TableResult(Schema):
    status: Literal["succeeded", "unverified"]
    answer: str | None
    check: Check
    model_calls: Literal[0] = 0
    ambiguous_rows: int | None = Field(default=None, ge=2, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def verified_answers_only(self) -> TableResult:
        passed = self.status == "succeeded"
        proof = self.check.field_evidence
        if (
            passed != self.check.passed
            or passed != self.check.independent
            or passed != bool(proof)
            or (proof and proof.source != "table")
            or (not passed and self.check.evidence)
            or self.check.assessment
        ):
            raise ValueError("查表结果缺少一致的核验记录")
        if (passed and not self.answer) or (not passed and self.answer is not None):
            raise ValueError("只能返回已核验的单元格原文")
        hint = self.check.field_clarification
        if (self.ambiguous_rows and (passed or self.check.detail != UNAVAILABLE["ambiguous"])) or (
            hint and self.ambiguous_rows != hint.matches
        ):
            raise ValueError("补充条件只适用于已确认有多个匹配行的查询")
        return self


def _empty(detail: str) -> TableResult:
    return TableResult(status="unverified", answer=None, check=unsure(detail))


def _cell(raw: str) -> str:
    value = " ".join(raw.split())
    if not 1 <= len(value) <= 60 or any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("单元格需包含 1 到 60 个可见字符")
    return escape(value)


def read_csv(path: Path) -> str:
    if not path.is_file():
        raise ValueError("请选择一个可读取的 CSV 或 TSV 文件")
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("文件超过 64 KiB，请先选出要查的小表")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("请选择 UTF-8 编码的 CSV 或 TSV 文件") from exc
    return render_table(text, "\t" if path.suffix.lower() == ".tsv" else ",")


def render_table(text: str, delimiter: str = ",") -> str:
    """Treat every input cell as inert text, including markup and formula-like values."""
    data: list[str] = []
    width = 0
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True):
            if not row:
                continue
            if not data:
                width = len(row)
                if not 2 <= width <= 12:
                    raise ValueError("需要 2 到 12 列，第一行必须是表头")
            if len(row) != width:
                raise ValueError("表头与数据行的列数不一致")
            if len(data) >= 16 or (len(data) + 1) * width > 128:
                raise ValueError("含表头最多 16 行，合计最多 128 格")
            cells = [_cell(v) for v in row]
            if not data and len(set(cells)) != width:
                raise ValueError("表头含有重名列")
            tag = "td" if data else "th"
            data.append("<tr>" + "".join(f"<{tag}>{v}</{tag}>" for v in cells) + "</tr>")
    except csv.Error as exc:
        raise ValueError("表格引号或换行格式有误") from exc
    if len(data) < 2:
        raise ValueError("需要表头和至少一行数据")
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">"
        "<title>本机表格</title><style>table{border-collapse:collapse;font:15px/1.4 sans-serif}"
        "td,th{padding:6px 10px;border:1px solid #ccd;white-space:nowrap;text-align:left}</style>"
        f"<table><thead>{data[0]}</thead><tbody>{''.join(data[1:])}</tbody></table></html>"
    )


@dataclass(frozen=True)
class Reading:
    obs: Observation
    probe: FieldProbe
    candidate: str | None
    matches: int


async def _read(page: Page, query: FieldQuery) -> Reading:
    probe = FieldProbe(query.model_copy(deep=True))
    obs, _ = await read_observation(page, Mode.AUTO, [], goal="只读表格", field=probe)
    obs.channels = ["dom", "ax"]
    return Reading(obs, probe, *lookup_cell(obs, query))


async def lookup_page(page: Page, query: FieldQuery) -> TableResult:
    """Find a literal value in two aligned observations and check private DOM evidence."""
    if not query.conditions:
        raise ValueError("查表需要至少一个行条件")
    if len(page.context.pages) != 1:
        return _empty("需要单独打开一页表格")
    first = await _read(page, query)
    # Reading the DOM and accessibility tree already crosses multiple browser
    # tasks. A page with scripts disabled cannot deliver requestAnimationFrame.
    last = await _read(page, query)
    if (
        len(page.context.pages) != 1
        or first.candidate != last.candidate
        or first.matches != last.matches
    ):
        return _empty("前后两次读到的表格内容或页面不同")
    check = first.probe.check(first.obs, last.probe, first.candidate or "")
    if not check.independent:
        multiple = first.matches > 1 and check.detail == UNAVAILABLE["ambiguous"]
        hint = check.field_clarification
        if hint and (not multiple or hint.matches != first.matches):
            return _empty("无法确认表格中匹配的行数")
        return TableResult(
            status="unverified",
            answer=None,
            check=check,
            ambiguous_rows=first.matches if multiple else None,
        )
    if not first.candidate or not check.passed:
        return _empty("无法对齐表头、完整数据行与原文。请使用单屏可见的普通静态表格")
    if not first.obs.url:
        check.evidence = ["本机表格"]
    return TableResult(status="succeeded", answer=first.candidate, check=check)


async def lookup_local(browser: Browser, query: FieldQuery, html: str) -> TableResult:
    """Open only generated content in an offline context with page scripts disabled."""
    async with await browser.new_context(
        offline=True,
        java_script_enabled=False,
        service_workers="block",
        accept_downloads=False,
        viewport={"width": 1100, "height": 720},
    ) as context:
        page = await context.new_page()
        await page.set_content(html)
        return await lookup_page(page, query)


async def lookup_url(
    browser: Browser, query: FieldQuery, url: str, origins: tuple[str, ...]
) -> TableResult:
    network = Network(None, origins)
    network.require(url)
    try:
        async with network_context(browser, network, url, 3000, scripts=False) as context:
            page = await context.new_page()
            response = await page.goto(url, wait_until="load")
            if not response or not response.ok:
                return _empty("未取得可读取的网页")
            network.require(page.url)
            return await lookup_page(page, query)
    except (TimeoutError, Error, PageChanged):
        # Avoid emitting a raw URL or page text in Playwright errors.
        return _empty("页面没有稳定加载，或在读取期间发生了跳转")
