"""Same 8 questions in three representations. No expected answer in the browser task."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from directory_site import HOME, ORIGIN, HoursSite
from playwright.async_api import Browser, Page

from webpilot.browser.network import Network
from webpilot.browser.session import BrowserSession
from webpilot.models import Budget, Check, Observation, Policy, RunRequest
from webpilot.runtime import PlaywrightEnv

Layout = Literal["rows", "columns", "blocks"]
LAYOUTS: tuple[Layout, ...] = ("rows", "columns", "blocks")


@dataclass(frozen=True)
class Board:
    title: str
    names: tuple[str, str, str, str]
    days: tuple[str, str]
    fields: tuple[str, str]
    # For each named location: both fields of the earlier day, then of the later day.
    slots: tuple[tuple[str, str, str, str], ...]
    questions: tuple[tuple[str, int, int], ...]
    reverse_days: bool


BOARDS = (
    Board(
        "城南展馆",
        ("墨池美术馆", "向晚影像馆", "青禾工艺馆", "锦桥民艺馆"),
        ("周六", "周日"),
        ("开馆时间", "闭馆时间"),
        (
            ("09:20", "18:30", "08:45", "16:15"),
            ("10:05", "16:50", "10:20", "17:40"),
            ("08:55", "19:15", "09:35", "18:55"),
            ("09:40", "17:35", "09:15", "18:00"),
        ),
        (
            ("查一下{}周六几点开馆", 0, 0),
            ("我想知道{}的周六闭馆时间", 0, 1),
            ("帮我看看{}周日什么时候开馆", 1, 0),
            ("请问{}周日几点闭馆", 1, 1),
        ),
        False,
    ),
    Board(
        "岛上通勤车",
        ("云湾环线", "落霞专线", "北岸运动线", "白石公园线"),
        ("周二", "周三"),
        ("首班时间", "末班时间"),
        (
            ("07:15", "21:50", "06:30", "21:40"),
            ("05:50", "20:45", "06:05", "20:10"),
            ("06:35", "22:00", "07:05", "21:30"),
            ("06:20", "20:20", "06:10", "20:25"),
        ),
        (
            ("我想知道{}周三末班车几点发车", 1, 1),
            ("看看{}的周三首班时间", 1, 0),
            ("查一下{}周二最后一班的时间", 0, 1),
            ("帮我查查{}周二最早一班是几点", 0, 0),
        ),
        True,
    ),
)
STYLE = """
*{box-sizing:border-box}body{margin:48px auto;width:800px;background:#f4f6f9;color:#192e44;
font:18px system-ui,sans-serif}h1{font-weight:600;font-size:26px}h2{font-size:22px}
ol{padding:0}li,section,table{background:white;border-radius:10px;padding:18px 24px}
li,p{display:flex;justify-content:space-between;align-items:center;margin:0 0 14px}
a{color:#14598d}table{width:100%;border-spacing:0}td,th{text-align:left;padding:14px;
border-bottom:1px solid #dfebf7}th,h3{color:#255773}h3{margin:4px 0 22px}
article{display:flex;gap:24px}section{flex:1}footer{margin-top:25px}
"""


@dataclass(frozen=True)
class Question:
    layout: Layout
    topic: int
    index: int

    @property
    def board(self) -> Board:
        return BOARDS[self.topic]

    @property
    def key(self) -> str:
        return f"{self.layout}-{self.topic}-{self.index}"

    @property
    def name(self) -> str:
        return self.board.names[self.index]

    @property
    def day(self) -> str:
        return self.board.days[self.board.questions[self.index][1]]

    @property
    def field(self) -> str:
        return self.board.fields[self.board.questions[self.index][2]]

    @property
    def cell(self) -> int:
        _, day, field = self.board.questions[self.index]
        return day * 2 + field

    @property
    def expected(self) -> str:
        return self.board.slots[self.index][self.cell]

    @property
    def destination(self) -> str:
        return f"{ORIGIN}/site/{self.index}"

    def request(self) -> RunRequest:
        return RunRequest(
            goal=self.board.questions[self.index][0].format(self.name) + "，只回答 HH:MM。",
            start_url=HOME,
            policy=Policy.MODEL,
            record=True,
            seed=9137 + self.topic,
            budget=Budget(steps=6, seconds=90, replans=3),
        )

    def evidence(self) -> list[str]:
        return [self.name, self.day, self.field, self.expected, self.destination]


def schedule() -> list[Question]:
    # Interleave layouts, rotating the starting layout for each question.
    return [
        Question(LAYOUTS[(offset + topic + index) % 3], topic, index)
        for offset in range(3)
        for index in (1, 3, 0, 2)
        for topic in (0, 1)
    ]


class TimetableSite(HoursSite):
    """The page generator gets the board and representation, never the task index."""

    def __init__(self, board: Board, layout: Layout):
        Network.__init__(self, None, (ORIGIN,))
        self.board = board
        self.layout = layout
        self.opened = []

    def detail(self, index: int) -> str:
        b = self.board
        days = b.days[::-1] if b.reverse_days else b.days
        fields = b.fields if b.reverse_days else b.fields[::-1]
        cells = {
            (day, field): b.slots[index][i * 2 + j]
            for i, day in enumerate(b.days)
            for j, field in enumerate(b.fields)
        }
        if self.layout == "blocks":
            body = ""
            for day in days:
                parts = "".join(
                    f"<p>{field} <time>{cells[day, field]}</time></p>" for field in fields
                )
                body += f"<section><h3>{day}</h3>{parts}</section>"
            return f"<article>{body}</article>"
        transposed = self.layout == "columns"
        columns, rows = (days, fields) if transposed else (fields, days)
        top = "".join(f'<th scope="col">{item}</th>' for item in columns)
        body = ""
        for label in rows:
            body += f'<tr><th scope="row">{label}</th>'
            for col in columns:
                value = cells[(col, label) if transposed else (label, col)]
                body += f"<td>{value}</td>"
            body += "</tr>"
        axis = "项目" if transposed else "日期"
        return f"<table><thead><tr><th>{axis}</th>{top}</tr></thead><tbody>{body}</tbody></table>"

    def page(self, path: str) -> str | None:
        b = self.board
        if path == "/hours":
            links = "".join(
                f'<li><strong>{b.names[i]}</strong><a href="/site/{i}">查看时刻</a></li>'
                for i in ((1, 3, 0, 2) if b.reverse_days else (2, 0, 3, 1))
            )
            content = f"<ol>{links}</ol>"
        elif match := re.fullmatch(r"/site/([0-3])", path):
            i = int(match[1])
            content = f'<h2>{b.names[i]}</h2>{self.detail(i)}<footer><a href="/hours">返回目录</a></footer>'
        else:
            return None
        return (
            f'<!doctype html><html lang="zh"><meta charset="utf-8"><title>{b.title}</title>'
            f"<style>{STYLE}</style><h1>{b.title}</h1><main>{content}</main></html>"
        )


async def visible_cell(page: Page, q: Question) -> str | None:
    """Cross-check the live row and column labels independently of their order."""
    if await page.locator("h2:visible").all_inner_texts() != [q.name]:
        return None
    if q.layout == "blocks":
        group = page.locator("section:visible").filter(
            has=page.get_by_role("heading", name=q.day, exact=True)
        )
        if await group.count() != 1:
            return None
        parts = [p.split() for p in await group.locator("p:visible").all_inner_texts()]
        if len(parts) != 2 or any(len(item) != 2 for item in parts):
            return None
        matches = [value for label, value in parts if label == q.field]
        return matches[0] if len(matches) == 1 else None
    headers = await page.locator("thead th:visible").all_inner_texts()
    if len(headers) != 3 or len(set(headers)) != 3:
        return None
    cells = []
    for row in await page.locator("tbody tr:visible").all():
        row_label = await row.locator("th:visible").all_inner_texts()
        values = await row.locator("td:visible").all_inner_texts()
        if len(row_label) != 1 or len(values) != 2:
            return None
        for header, value in zip(headers[1:], values, strict=True):
            if {row_label[0], header} == {q.field, q.day}:
                cells.append(value)
    return cells[0] if len(cells) == 1 else None


class TimetableEnv(PlaywrightEnv):
    def __init__(self, session: BrowserSession, site: TimetableSite, question: Question):
        super().__init__(session)
        self.site = site
        self.question = question

    async def verify(self, observation: Observation, answer: str) -> Check:
        q = self.question
        if (
            observation.url == q.destination
            and self.site.opened
            and self.site.opened[-1] == q.destination
            and answer.strip() == q.expected
            and await visible_cell(self.session.page, q) == q.expected
            and await self.session.is_current(observation)
        ):
            return Check(
                passed=True, detail="已核对地点、日期、项目、时刻和回答格式", evidence=q.evidence()
            )
        return Check(passed=False, detail="请核对地点、日期和所问项目，只回答 HH:MM")


@asynccontextmanager
async def environment(browser: Browser, q: Question) -> AsyncIterator[TimetableEnv]:
    site = TimetableSite(q.board, q.layout)
    context = await browser.new_context(
        viewport={"width": 1100, "height": 720},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        accept_downloads=False,
        service_workers="block",
        reduced_motion="reduce",
        permissions=[],
        color_scheme="light",
    )
    try:
        context.set_default_timeout(q.request().budget.action_ms)
        await site.install(context, HOME)
        session = BrowserSession(context, site, q.request())
        await session.start(HOME)
        yield TimetableEnv(session, site, q)
    finally:
        await context.close()
        await site.close()
