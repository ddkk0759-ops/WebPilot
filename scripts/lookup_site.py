"""Small local reference cards. The page renderer never sees the question or field index."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from html import escape
from typing import Literal

from directory_site import ORIGIN, HoursSite
from playwright.async_api import Browser, Page

from webpilot.browser.network import Network
from webpilot.browser.session import BrowserSession
from webpilot.models import Budget, Check, Observation, Policy, RunRequest
from webpilot.runtime import PlaywrightEnv

DETAIL = ORIGIN + "/card"
STYLE = """
*{box-sizing:border-box}body{background:#f3f6f8;color:#233453;font:19px system-ui,sans-serif;
margin:72px auto;width:740px}main{padding:34px 48px 42px;background:white;
border-radius:16px;border-top:5px solid #156865}h1{font-size:26px;margin:0}
dl,table,ul{margin:22px 0 30px;padding:0;width:100%;border-collapse:collapse}
div,li{display:flex;align-items:center;justify-content:space-between}
div,li,th,td{padding:16px 4px;border-bottom:1px solid #dae2ef}
td{text-align:right}dt,th,span{color:#4c647f;text-align:left;font-weight:500}
a{font-size:16px;color:#176754}b{font-weight:600}"""
Layout = Literal["list", "table", "terms"]


@dataclass(frozen=True)
class Card:
    name: str
    layout: Layout
    items: tuple[tuple[str, str], ...]


CARDS = (
    Card(
        "潮间带图鉴",
        "list",
        (("馆藏编号", "CJ-0068"), ("索书号", "Q178.5"), ("馆藏位置", "东楼三层")),
    ),
    Card(
        "北岭步道",
        "table",
        (("全程里程", "8.7 公里"), ("短线里程", "3.2 公里"), ("累计爬升", "412 米")),
    ),
    Card(
        "红枫驿站",
        "terms",
        (("咨询柜台", "一楼西侧"), ("退还柜台", "二楼东侧"), ("自助机", "B 区")),
    ),
    Card("春季版画展", "terms", (("策展人", "孟新竹"), ("主展厅", "白鹭厅"), ("特展厅", "松风厅"))),
    Card("落霞号", "list", (("到达站台", "12B"), ("出发站台", "07A"), ("检票口", "南区 3 号"))),
    Card("汀兰球场", "table", (("普通场地", "6 片"), ("训练场地", "4 片"), ("看台容量", "180 人"))),
    Card(
        "山谷合唱节", "table", (("入场口", "双桂门"), ("离场口", "听雨门"), ("演出厅", "晨光剧场"))
    ),
    Card(
        "飞梭工作室",
        "terms",
        (("初级班教室", "松楼 105"), ("进阶班教室", "松楼 150"), ("教研室", "桐楼 402")),
    ),
    Card(
        "漆艺样本", "list", (("借展编号", "ZQ-2601"), ("馆内编号", "ZQ-2610"), ("保存等级", "二级"))
    ),
    Card(
        "金港班车", "list", (("上车地点", "北广场"), ("下车地点", "水杉路口"), ("行李架", "车尾"))
    ),
    Card(
        "新月温室", "terms", (("夜间温度", "17.5 ℃"), ("日间温度", "23.8 ℃"), ("相对湿度", "68%"))
    ),
    Card(
        "纸雕体验课",
        "table",
        (("成人材料包", "46 元"), ("儿童材料包", "28 元"), ("课时", "75 分钟")),
    ),
)
FORMS = (
    "查询{}的{}，只回答字段值。",
    "帮我看看{}的{}，只返回原文。",
    "请问{}的{}是什么？只给出对应的值。",
    "查一下{}的{}，只写结果。",
)


@dataclass(frozen=True)
class Question:
    index: int
    field: int
    wording: int

    @property
    def card(self) -> Card:
        return CARDS[self.index]

    @property
    def key(self) -> str:
        return f"{self.card.layout}-{self.index}-{self.field}"

    @property
    def expected(self) -> str:
        return self.card.items[self.field][1]

    @property
    def label(self) -> str:
        return self.card.items[self.field][0]

    def request(self) -> RunRequest:
        return RunRequest(
            start_url=DETAIL,
            goal=FORMS[self.wording].format(self.card.name, self.label),
            policy=Policy.MODEL,
            record=True,
            seed=8081 + self.index,
            budget=Budget(steps=5, seconds=80, replans=3),
        )


def schedule() -> list[Question]:
    return [
        Question(i, (i + shift) % 3, (i + shift) % 4)
        for shift in range(2)
        for i in range(len(CARDS))
    ]


class CardSite(HoursSite):
    def __init__(self, card: Card):
        Network.__init__(self, None, (ORIGIN,))
        self.card = card
        self.opened = []

    def page(self, path: str) -> str | None:
        if path == "/hours":
            return '<!doctype html><meta charset="utf-8"><title>资料索引</title><a href="/card">查看资料</a>'
        if path != "/card":
            return None
        shell, row = {
            "table": ("table", '<tr><th scope="row">{}</th><td>{}</td></tr>'),
            "list": ("ul", "<li><span>{}</span><b>{}</b></li>"),
            "terms": ("dl", "<div><dt>{}</dt><dd>{}</dd></div>"),
        }[self.card.layout]
        items = "".join(row.format(escape(k), escape(v)) for k, v in self.card.items)
        return (
            '<!doctype html><html lang="zh"><meta charset="utf-8"><title>资料详情</title>'
            f"<style>{STYLE}</style><main><h1>{escape(self.card.name)}</h1>"
            f"<{shell}>{items}</{shell}>"
            '<a href="/hours">返回索引</a></main></html>'
        )


async def visible_value(page: Page, name: str, field: str) -> str | None:
    if await page.locator("h1:visible").all_inner_texts() != [name]:
        return None
    matches = []
    for row in await page.locator("tr:visible,li:visible,dl>div:visible").all():
        cells = await row.locator(":scope > :visible").all_inner_texts()
        if len(cells) != 2:
            return None
        if cells[0] == field:
            matches.append(cells[1])
    return matches[0] if len(matches) == 1 else None


class CardEnv(PlaywrightEnv):
    def __init__(self, session: BrowserSession, site: CardSite, question: Question):
        super().__init__(session)
        self.site = site
        self.question = question

    async def verify(self, observation: Observation, answer: str) -> Check:
        q = self.question
        if (
            observation.url == DETAIL
            and self.site.opened
            and self.site.opened[-1] == DETAIL
            and answer.strip() == q.expected
            and await visible_value(self.session.page, q.card.name, q.label) == q.expected
            and await self.session.is_current(observation)
        ):
            return Check(
                passed=True,
                detail="可见标题、字段和回答一致",
                evidence=[q.card.name, q.label, q.expected],
            )
        return Check(passed=False, detail="请核对条目、字段和回答格式")


@asynccontextmanager
async def environment(browser: Browser, q: Question) -> AsyncIterator[CardEnv]:
    site = CardSite(q.card)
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
        await site.install(context, DETAIL)
        session = BrowserSession(context, site, q.request())
        await session.start(DETAIL)
        yield CardEnv(session, site, q)
    finally:
        await context.close()
        await site.close()
