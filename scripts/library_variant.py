"""Original, isolated catalogue variants for testing discovery without a public website."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from library_demo import CatalogEnv, Task
from library_site import BOOKS, BRANCHES, ORIGIN, Book, Library
from playwright.async_api import Browser, BrowserContext

from webpilot.browser.session import BrowserSession
from webpilot.models import Budget, Check, Mode, Observation, Policy, RunRequest

ASSETS = Path(__file__).with_name("library")
VARIANTS = {
    "native": "原生链接",
    "listener": "动态点击监听",
    "hover": "悬停展开",
    "scroll": "滚动后加载",
    "combined": "滚动与动态监听",
    "absent": "目标未收录",
}
SEEDS = (3061, 3091, 3119)


@dataclass(frozen=True)
class Sample:
    variant: str
    seed: int
    task: Task

    @property
    def key(self) -> str:
        return f"{self.variant}-{self.seed}-{self.task.book.id}"

    @property
    def detail(self) -> str:
        return f"{ORIGIN}/books/{self.task.book.id}"

    def request(self, *, record: bool) -> RunRequest:
        return RunRequest(
            goal=self.task.goal + "如果页面明确说明目标书目未收录，只回答“未收录”。",
            mode=Mode.AUTO,
            seed=self.seed,
            policy=Policy.MODEL,
            start_url=self.task.start_url,
            budget=Budget(steps=9, seconds=150, replans=3),
            record=record,
        )


def schedule(seeds: tuple[int, ...] = SEEDS) -> list[Sample]:
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("请使用不重复的种子")
    variants = list(VARIANTS)
    books = [book for book in BOOKS if book.title == BOOKS[0].title]
    rows = []
    for i, seed in enumerate(seeds):
        branch = BRANCHES[i % len(BRANCHES)]
        start = i % len(variants)
        for j, variant in enumerate(variants[start:] + variants[:start]):
            for book in books if (i + j) % 2 == 0 else books[::-1]:
                rows.append(Sample(variant, seed, Task(book, branch, from_results=True)))
    return rows


class Shelf(Library):
    """The agent receives no expected book, page markers, or solution paths."""

    def __init__(self, sample: Sample):
        super().__init__(sample.seed)
        self.sample = sample
        self.css += (ASSETS / "reveal.css").read_text(encoding="utf-8")

    async def install(self, context: BrowserContext, start_url: str) -> None:
        await super().install(context, start_url)
        await context.add_init_script(path=ASSETS / "reveal.js")

    def row(self, book: Book) -> str:
        variant = self.sample.variant
        destination = f"/books/{book.id}?q={quote(book.title, safe='')}"
        marker = f'data-book="{book.id}" class="entry"'
        link = f'<a {marker} href="{destination}">查看馆藏</a>'
        label = book.subject
        if variant in {"combined", "listener"}:
            link = f'<span {marker} data-action="{destination}">查看馆藏</span>'
        elif variant == "hover":
            link = (
                '<div class="menu"><span class="entry" aria-haspopup="menu">'
                f"更多选项　▾</span>{link}</div>"
            )
        elif variant == "absent" and book == self.sample.task.book:
            # Same cursor and label, no listener, href or ARIA role.
            link = f'<span data-book="{book.id}" class="entry no-copy">查看馆藏</span>'
            label = "未收录 · 仅有书目资料"
        return f"""
        <article>{self.cover(book)}
          <div><span class="label">{label}</span><h2>{book.title}</h2>
            <p>{book.author} 著　·　{book.publication}</p></div>
          {link}
        </article>"""

    def results(self, q: str) -> str:
        variant = self.sample.variant
        rows = "".join(self.row(b) for b in self.books if b.title == BOOKS[0].title)
        title = "同名书目 · 2 本"
        note = "请核对作者后查看馆藏"
        if variant == "hover":
            note = "将鼠标悬停在更多选项上查看馆藏"
        elif variant == "absent":
            note = "未收录的书目暂无馆藏入口"
        elif variant in {"scroll", "combined"}:
            note = "请向下滚动书目列表加载下一批"
            title = "检索结果 · 正在分批展示"
            rows = f"""
              <section class="results-window" aria-label="书目列表" data-delay="{80 + self.sample.seed % 150}">
                <div class="preview"><p>本批没有完全匹配的书目</p></div>
                <p class="more">↓　向下滚动列表以加载更多书目</p>
              </section>
              <template id="next-rows">{rows}</template>"""
        return f"""
          <div class="search"><h1>《{BOOKS[0].title}》</h1><p>按书名检索</p></div>
          <div class="heading"><h2 class="page-mark">{title}</h2><p>{note}</p></div>
          {rows}"""


class ShelfEnv(CatalogEnv):
    async def verify(self, observation: Observation, answer: str) -> Check:
        if not isinstance(self.site, Shelf) or self.site.sample.variant != "absent":
            return await super().verify(observation, answer)
        book = self.task.book
        if not self.searched or observation.url != ORIGIN + "/search":
            return Check(passed=False, detail="请在当前检索结果中核对作者和收录状态")
        row = self.session.page.locator("article:visible").filter(has_text=book.author)
        if (
            await row.count() != 1
            or "未收录" not in await row.inner_text()
            or not await self.session.is_current(observation)
            or answer.strip() != "未收录"
        ):
            return Check(passed=False, detail="回答与目标书目的收录状态不符")
        return Check(
            passed=True, detail="已核对作者和收录状态", evidence=[book.title, book.author, "未收录"]
        )


@asynccontextmanager
async def shelf_environment(
    browser: Browser, sample: Sample, request: RunRequest
) -> AsyncIterator[ShelfEnv]:
    site = Shelf(sample)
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
        await site.install(context, sample.task.start_url)
        session = BrowserSession(context, site, request)
        await session.start(sample.task.start_url)
        yield ShelfEnv(session, sample.task, site)
    finally:
        await context.close()
        await site.close()
