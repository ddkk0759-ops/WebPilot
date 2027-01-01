"""Read-only opening hours on a local, intercepted origin, with an independent verifier."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal, NamedTuple
from urllib.parse import urlsplit

from playwright.async_api import Browser, BrowserContext, Route

from webpilot.browser.network import Network
from webpilot.browser.session import BrowserSession
from webpilot.models import Budget, Check, Observation, Policy, RunRequest, Schema
from webpilot.runtime import PlaywrightEnv

ORIGIN = "https://hours.webpilot.test"
HOME = ORIGIN + "/hours"
Category = Literal["ferry", "gallery", "service"]


class Directory(NamedTuple):
    title: str
    sites: tuple[str, str, str, str]
    label: str
    status: str
    fact: str
    explicit: str
    spoken: str


DIRECTORIES: dict[Category, Directory] = {
    "ferry": Directory(
        "渡口时刻表",
        ("江湾码头", "松林渡口", "银沙码头", "石桥渡口"),
        "查看首班",
        "今日停航",
        "首班时间",
        "查询{}的首班时间。如果该站点今日停航，只回答“今日停航”。",
        "帮我看看{}几点有第一班船，要是今日停航就回我“今日停航”。",
    ),
    "gallery": Directory(
        "展厅开放时间",
        ("造纸展厅", "木器展厅", "玻璃展厅", "染织展厅"),
        "开放安排",
        "布展中",
        "开门时间",
        "查看{}的开门时间。若页面显示该场馆布展中，只回答“布展中”。",
        "请问{}什么时候开门？遇到布展中就直接说「布展中」就行。",
    ),
    "service": Directory(
        "街道办事窗口",
        ("紫藤窗口", "明泉窗口", "湖心窗口", "兰台窗口"),
        "服务时间",
        "停止受理",
        "开始受理",
        "查询{}的受理时间。如果显示该窗口停止受理，只回答“停止受理”。",
        "想打听下{}早上几点开始受理，万一停止受理就告诉我“停止受理”。",
    ),
}
STYLE = """
*{box-sizing:border-box}body{margin:32px auto;width:760px;color:#142b40;background:#f6f8fb;
font:18px system-ui,sans-serif}h1{font-size:28px}main{border:1px solid #d6dfec;
border-radius:16px;overflow:hidden;background:white}table{width:100%;border-collapse:collapse}
td{padding:22px}tr+tr,article+article,div+div{border-top:1px solid #d6dfec}
article,div{padding:22px;display:flex;align-items:center;justify-content:space-between}
strong{width:9em}span{color:#58718a}a{color:#124abe}h2,p{margin:24px}time{font-weight:bold}"""


class Visit(Schema):
    category: Category
    shift: int
    available: bool
    spoken: bool

    @property
    def directory(self) -> Directory:
        return DIRECTORIES[self.category]

    @property
    def key(self) -> str:
        return f"{self.category}-{self.shift}-{'open' if self.available else 'closed'}-{'spoken' if self.spoken else 'explicit'}"

    @property
    def order(self) -> list[int]:
        return [3, 2, 0, 1] if self.shift else [1, 0, 3, 2]

    @property
    def target(self) -> int:
        return (1 - self.shift) if self.available else self.shift

    @property
    def name(self) -> str:
        return self.directory.sites[self.target]

    def time(self, index: int) -> str:
        # Times and positions both change between the two editions of a directory.
        section = list(DIRECTORIES).index(self.category)
        return f"{7 + (index + 2 * self.shift + section) % 4:02d}:{(index * 15 + self.shift * 5 + section * 10) % 60:02d}"

    @property
    def expected(self) -> str:
        return self.time(self.target) if self.available else self.directory.status

    @property
    def destination(self) -> str:
        return f"{ORIGIN}/site/{self.target}" if self.available else HOME

    def request(self) -> RunRequest:
        wording = self.directory.spoken if self.spoken else self.directory.explicit
        return RunRequest(
            start_url=HOME,
            goal=wording.format(self.name),
            policy=Policy.MODEL,
            record=True,
            seed=7817 + self.shift,
            budget=Budget(steps=6, seconds=90, replans=3),
        )

    def correct(self, answer: str) -> bool:
        if not self.available:
            return answer.strip() == self.expected
        # Permit the site and field labels, but reject a negation, an alternative
        # time or bare prose with no value. Do not grade by string containment.
        clock = self.expected.replace(":", "[:：]")
        if clock.startswith("0"):
            clock = "0?" + clock[1:]
        return bool(
            re.fullmatch(
                rf"(?:{self.name}(?:的)?\s*)?(?:{self.directory.fact}\s*)?"
                rf"(?:为|是|[:：])?\s*{clock}[。.]?",
                answer.strip(),
            )
        )


def schedule() -> list[Visit]:
    return [
        Visit(category=kind, shift=shift, available=available, spoken=spoken)
        for shift in (0, 1)
        for i, kind in enumerate(DIRECTORIES)
        for available in ((True, False) if (i + shift) % 2 else (False, True))
        for spoken in (available, not available)
    ]


class HoursSite(Network):
    def __init__(self, visit: Visit):
        super().__init__(None, (ORIGIN,))
        self.visit = visit
        self.opened: list[str] = []

    async def install(self, context: BrowserContext, start_url: str) -> None:
        self.require(start_url)
        await context.route("**/*", self._handle)
        await context.route_web_socket("**/*", self._deny_socket)

    def page(self, path: str) -> str | None:
        visit, d = self.visit, self.visit.directory
        content = ""
        if path == "/hours":
            for index in visit.order:
                name = d.sites[index]
                closed = index == visit.shift
                state = d.status if closed else "正常开放"
                control = (
                    f"<span>{d.label}</span>"
                    if closed
                    else f'<a href="/site/{index}">{d.label}</a>'
                )
                if visit.category == "ferry":
                    content += f"<tr><td>{name}</td><td>{state}</td><td>{control}</td></tr>"
                elif visit.category == "gallery":
                    content += (
                        f"<article><strong>{name}</strong><span>{state}</span>{control}</article>"
                    )
                else:
                    content += f'<div role="listitem"><strong>{name}</strong><span>{state}</span>{control}</div>'
            if visit.category == "ferry":
                content = "<table>" + content + "</table>"
            elif visit.category == "service":
                content = '<section role="list">' + content + "</section>"
        elif match := re.fullmatch(r"/site/([0-3])", path):
            index = int(match[1])
            if index == visit.shift:
                return None
            content = (
                f"<h2>{d.sites[index]}</h2><p>{d.fact} <time>{visit.time(index)}</time></p>"
                '<p><a href="/hours">返回全部地点</a></p>'
            )
        else:
            return None
        return (
            f'<!doctype html><html lang="zh"><meta charset="utf-8"><title>{d.title}</title>'
            f"<style>{STYLE}</style><h1>{d.title}</h1><main>{content}</main></html>"
        )

    async def _remote(self, route: Route, item: str) -> None:
        url = urlsplit(route.request.url)
        if item != ORIGIN or url.query or route.request.resource_type != "document":
            await route.abort("blockedbyclient")
            return
        body = self.page(url.path)
        if body and url.path != "/hours":
            self.opened.append(ORIGIN + url.path)
        await route.fulfill(
            status=200 if body else 404,
            body=body or "没有此地点",
            content_type="text/html; charset=utf-8",
            headers={
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
                "Cache-Control": "no-store",
            },
        )


class HoursEnv(PlaywrightEnv):
    def __init__(self, session: BrowserSession, site: HoursSite):
        super().__init__(session)
        self.site = site

    async def verify(self, observation: Observation, answer: str) -> Check:
        v = self.site.visit
        page = self.session.page
        if v.available:
            ok = (
                self.site.opened
                and self.site.opened[-1] == v.destination
                and await page.locator("h2:visible").all_inner_texts() == [v.name]
                and await page.locator("time:visible").all_inner_texts() == [v.expected]
            )
        else:
            group = page.locator("tr:visible, article:visible, [role=listitem]:visible").filter(
                has_text=v.name
            )
            ok = await group.count() == 1 and v.expected in await group.inner_text()
        if not (
            ok
            and observation.url == v.destination
            and await self.session.is_current(observation)
            and v.correct(answer)
        ):
            return Check(passed=False, detail="请核对地点和页面上的具体时间或状态")
        return Check(
            passed=True,
            detail="已核对地点、页面和答案",
            evidence=[v.name, v.expected, v.destination],
        )


@asynccontextmanager
async def environment(browser: Browser, visit: Visit) -> AsyncIterator[HoursEnv]:
    site = HoursSite(visit)
    request = visit.request()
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
        context.set_default_timeout(request.budget.action_ms)
        await site.install(context, HOME)
        session = BrowserSession(context, site, request)
        await session.start(HOME)
        yield HoursEnv(session, site)
    finally:
        await context.close()
        await site.close()
