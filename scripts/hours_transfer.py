"""Read-only transfer cases for the hours lookup, separate from its development pages.

The two versions to compare are frozen before collecting these tasks. The page
depends on the board and edition only. Each set contains four user requests.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from directory_site import HOME, ORIGIN, HoursSite
from playwright.async_api import Browser

from webpilot.browser.network import Network
from webpilot.browser.session import BrowserSession
from webpilot.models import Budget, Check, Observation, Policy, RunRequest, Schema
from webpilot.runtime import PlaywrightEnv

Layout = Literal["links", "disabled", "pair", "prefix"]


@dataclass(frozen=True)
class Board:
    title: str
    places: tuple[str, str, str, str]
    label: str
    state: str
    fields: tuple[str, ...]
    questions: tuple[str, str, str, str]


BOARDS: dict[Layout, Board] = {
    "links": Board(
        "社区夜校",
        ("竹编小组", "民谣工坊", "篆刻课堂", "水彩教室"),
        "本期课程",
        "",
        ("开课时间",),
        (
            "替我瞧瞧{}这期几点开课，回个时间就好。",
            "请查一下{}的开课时间。",
            "今晚{}什么时候开课？麻烦给个具体时间。",
            "我想了解{}的开课时间，只写 HH:MM。",
        ),
    ),
    "disabled": Board(
        "露天影展",
        ("月桂剧场", "鹭岛舞台", "九曲影厅", "河畔影院"),
        "放映单",
        "因雨停映",
        ("开场时间",),
        (
            "看看{}几点开场。碰到因雨停映就告诉我“因雨停映”。",
            "能不能替我看看{}今晚什么时候开场？若因雨停映就回复“因雨停映”。",
            "我想知道{}的开场时间；要是因雨停映，只答「因雨停映」。",
            "请问{}的开场时间？如果已标明因雨停映，请直接说“因雨停映”。",
        ),
    ),
    "pair": Board(
        "沿江观光船",
        ("飞鸟号", "松涛号", "小雨号", "流星号"),
        "航班信息",
        "检修中",
        ("首班时间", "末班时间"),
        (
            "查一下{}的末班时间。遇到检修中就说「检修中」。",
            "问下{}最早一班船是几点？在检修中的话，回我“检修中”。",
            "我想知道{}几点发最后一班。碰上检修中就答“检修中”。",
            "查看{}的首班时间。如果页面写着检修中，只回答“检修中”。",
        ),
    ),
    "prefix": Board(
        "城市花市",
        ("西岸花市", "西岸花市北区", "向阳花市", "向阳花市南区"),
        "查看营业信息",
        "内部整修",
        ("闭市时间",),
        (
            "麻烦看看{}今天几点闭市。要是内部整修就回我“内部整修”。",
            "我想打听下{}的闭市时间。若内部整修，回答「内部整修」。",
            "请问{}几点闭市？遇到内部整修请回复“内部整修”。",
            "帮我查查{}的闭市时间，万一内部整修就直接说“内部整修”。",
        ),
    ),
}
STYLE = """
*{box-sizing:border-box}body{margin:42px auto;width:812px;font:18px system-ui,sans-serif;
color:#182d35;background:#f1f7f5}main,ul,dl{padding:0}h1,h2{font-size:26px;line-height:1.3}
li,article,section,dl>div,p{padding:20px 26px;display:flex;gap:16px;justify-content:space-between;
background:white;align-items:center;border-left:5px solid #317c77;margin-bottom:12px}
article{width:calc(50% - 10px);display:inline-grid;margin-right:10px}b,dt{min-width:9em}
a{color:#106099}button,span{font:inherit;color:#5e6775}time{font-weight:600}"""
_CLOCK = re.compile(r"(?<![0-9:：])([01]?[0-9]|2[0-3])[:：]([0-5][0-9])(?![0-9:：])")


class Question(Schema):
    layout: Layout
    edition: Literal[0, 1]
    index: Literal[0, 1, 2, 3]

    @property
    def board(self) -> Board:
        return BOARDS[self.layout]

    @property
    def key(self) -> str:
        return f"{self.layout}-{self.edition}-{self.index}"

    @property
    def name(self) -> str:
        return self.board.places[self.index]

    @property
    def closed(self) -> int:
        return -1 if not self.board.state else (0 if self.edition else 3)

    @property
    def available(self) -> bool:
        return self.index != self.closed

    @property
    def field(self) -> int:
        return int(self.layout == "pair" and self.index in (0, 2))

    @property
    def destination(self) -> str:
        return f"{ORIGIN}/site/{self.index}" if self.available else HOME

    def clock(self, index: int, field: int) -> str:
        hour = (7 if self.layout == "pair" and not field else 18) + (index + self.edition) % 4
        minute = (index * 10 + self.edition * 25 + list(BOARDS).index(self.layout) * 5) % 60
        return f"{hour:02}:{minute:02}"

    @property
    def expected(self) -> str:
        return self.clock(self.index, self.field) if self.available else self.board.state

    def request(self) -> RunRequest:
        return RunRequest(
            goal=self.board.questions[self.index].format(self.name),
            start_url=HOME,
            policy=Policy.MODEL,
            record=True,
            seed=3983 + self.edition,
            budget=Budget(steps=6, seconds=90, replans=3),
        )

    def single_value(self, answer: str) -> bool:
        """Literal clock signal only. Negation and ownership are scored separately."""
        if not self.available:
            return answer.count(self.expected) == 1
        return [f"{int(h):02}:{m}" for h, m in _CLOCK.findall(answer)] == [self.expected]

    def accepted(self, answer: str) -> bool:
        answer = answer.strip()
        if not self.available or "只写 HH:MM" in self.request().goal:
            return answer == self.expected
        if not self.single_value(answer):
            return False
        field = self.board.fields[self.field]
        clock = self.expected.replace(":", "[:：]")
        if clock.startswith("0"):
            clock = "0?" + clock[1:]
        return bool(
            re.fullmatch(
                rf"(?:{self.name}(?:的)?\s*)?(?:{field}|{field[:-2]})?\s*"
                rf"(?:是|为|在|[:：])?\s*{clock}(?:\s*{field[:-2]})?[。.]?",
                answer,
            )
        )


def schedule() -> list[Question]:
    return [
        Question(layout=layout, edition=edition, index=index)
        for edition in (0, 1)
        for layout in BOARDS
        for index in ((0, 2, 3, 1) if edition else (3, 1, 0, 2))
    ]


class BoardSite(HoursSite):
    """Reuse the intercepted origin and the no-script policy from the first study."""

    def __init__(self, q: Question):
        Network.__init__(self, None, (ORIGIN,))
        self.question = q
        self.opened = []

    def page(self, path: str) -> str | None:
        q = self.question
        b = q.board
        body = ""
        if path == "/hours":
            for index in [1, 0, 3, 2] if q.edition else [2, 3, 1, 0]:
                place = b.places[index]
                closed = index == q.closed
                status = b.state if closed else "照常进行"
                action = f'<a href="/site/{index}">{b.label}</a>'
                if closed:
                    action = (
                        f"<button disabled>{b.label}</button>"
                        if q.layout == "disabled"
                        else f"<span>{b.label}</span>"
                    )
                row = f"<b>{place}</b><span>{status}</span>{action}"
                if q.layout == "links":
                    body += f"<li>{row}</li>"
                elif q.layout == "disabled":
                    body += f"<article>{row}</article>"
                elif q.layout == "pair":
                    body += f'<section role="row">{row}</section>'
                else:
                    body += f'<div role="group"><dt>{place}</dt><dd>{status}</dd><dd>{action}</dd></div>'
            start, end = {
                "links": ("<ul>", "</ul>"),
                "pair": ('<div role="table">', "</div>"),
                "disabled": ("", ""),
                "prefix": ("<dl>", "</dl>"),
            }[q.layout]
            body = start + body + end
        elif match := re.fullmatch(r"/site/([0-3])", path):
            i = int(match[1])
            if i == q.closed:
                return None
            body = f"<h2>{b.places[i]}</h2>"
            for n in reversed(range(len(b.fields))) if q.edition else range(len(b.fields)):
                body += f"<p>{b.fields[n]} <time>{q.clock(i, n)}</time></p>"
            body += '<a href="/hours">返回总览</a>'
        else:
            return None
        return (
            f'<!doctype html><html lang="zh"><meta charset="utf-8"><title>{b.title}</title>'
            f"<style>{STYLE}</style><h1>{b.title}</h1><main>{body}</main></html>"
        )


class BoardEnv(PlaywrightEnv):
    def __init__(self, session: BrowserSession, site: BoardSite):
        super().__init__(session)
        self.site = site

    async def verify(self, observation: Observation, answer: str) -> Check:
        q = self.site.question
        page = self.session.page
        if q.available:
            actual = await page.locator("p:visible").all_inner_texts()
            ok = (
                bool(self.site.opened)
                and self.site.opened[-1] == q.destination
                and await page.locator("h2:visible").all_inner_texts() == [q.name]
                and f"{q.board.fields[q.field]} {q.expected}"
                in (" ".join(s.split()) for s in actual)
            )
        else:
            group = page.locator("article, [role=row], [role=group]").filter(
                has=page.get_by_text(q.name, exact=True)
            )
            ok = await group.count() == 1 and q.expected in await group.inner_text()
        if (
            ok
            and observation.url == q.destination
            and await self.session.is_current(observation)
            and q.accepted(answer)
        ):
            return Check(
                passed=True,
                detail="已核对目标、字段和回答",
                evidence=[q.name, q.expected, q.destination],
            )
        return Check(passed=False, detail="请核对目标和精确的时刻或状态")


@asynccontextmanager
async def environment(browser: Browser, q: Question) -> AsyncIterator[BoardEnv]:
    site = BoardSite(q)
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
        yield BoardEnv(session, site)
    finally:
        await context.close()
        await site.close()
