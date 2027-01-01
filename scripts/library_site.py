"""A small original, read-only library website for a new-domain demonstration.

All navigation is intercepted in one isolated browser context. No DNS, web
server, or external network is used for the site. The model client is separate.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from html import escape
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from playwright.async_api import BrowserContext, Route

from webpilot.browser.network import Network

ORIGIN = "https://library.webpilot.test"
STYLE = Path(__file__).with_name("library") / "site.css"


@dataclass(frozen=True)
class Book:
    id: str
    title: str
    author: str
    subject: str
    publication: str
    color: str


BOOKS = (
    Book("632", "潮汐的背面", "沈清岚", "海洋随笔", "白帆文艺出版社 · 2024", "blue"),
    Book("425", "潮汐的背面", "林映南", "短篇小说", "苔原图书 · 2022", "clay"),
    Book("179", "远山来信", "沈清岚", "旅行随笔", "白帆文艺出版社 · 2023", "field"),
)


@dataclass(frozen=True)
class Branch:
    id: str
    name: str
    room: str


BRANCHES = (
    Branch("river", "江湾馆", "二层 · 文学区"),
    Branch("north", "北园馆", "三层 · 综合区"),
    Branch("east", "东桥馆", "一层 · 新书区"),
)


class Library(Network):
    def __init__(self, seed: int):
        super().__init__(None, (ORIGIN,))
        rng = random.Random(seed)
        self.books = rng.sample(BOOKS, k=len(BOOKS))
        self.branches = rng.sample(BRANCHES, k=len(BRANCHES))
        pairs = [(book, branch) for book in BOOKS for branch in BRANCHES]
        codes = rng.sample(range(100, 1000), k=len(pairs))
        self.codes = {
            pair: f"I2{rng.randint(10, 99)}-{code}" for pair, code in zip(pairs, codes, strict=True)
        }
        self.css = STYLE.read_text(encoding="utf-8")

    async def install(self, context: BrowserContext, start_url: str) -> None:
        self.require(start_url)
        await context.route("**/*", self._handle)
        await context.route_web_socket("**/*", self._deny_socket)

    async def _remote(self, route: Route, item: str) -> None:
        # The inherited handler accepts only the exact synthetic origin and GET/HEAD.
        # Every request is fulfilled here or aborted. There is no network fallback.
        if item != ORIGIN or route.request.resource_type != "document":
            await route.abort("blockedbyclient")
            return
        url = urlsplit(route.request.url)
        q = parse_qs(url.query).get("q", [""])[0].strip()[:90]
        content = self.page(url.path, q)
        await route.fulfill(
            status=200 if content else 404,
            content_type="text/html; charset=utf-8",
            body=content or "该书目不存在",
            headers={
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                "img-src data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                "Cache-Control": "no-store",
            },
        )

    @staticmethod
    def form(q: str = "") -> str:
        return f"""
        <form action="/search" method="get" role="search">
          <input name="q" type="search" aria-label="书名或作者" value="{escape(q)}"
            placeholder="输入书名或作者" maxlength="90" required>
          <button type="submit">检索</button>
        </form>"""

    @staticmethod
    def cover(book: Book) -> str:
        return f'<div class="cover {book.color}" aria-hidden="true"><span>{book.title}</span></div>'

    def results(self, q: str) -> str:
        query = re.sub(r"[《》“”「」\s]", "", q)
        books = [
            b
            for b in self.books
            if query and any(query in field or field in query for field in (b.title, b.author))
        ]
        items = "".join(
            f"""
            <article>
              {self.cover(b)}
              <div><span class="label">{b.subject}</span>
                <h2>{b.title}</h2><p>{b.author} 著　·　{b.publication}</p>
              </div>
              <a class="open" href="/books/{b.id}?q={quote(q, safe="")}"
                 aria-label="查看馆藏 《{b.title}》 {b.author} 著">查看馆藏<span aria-hidden="true">　→</span></a>
            </article>"""
            for b in books
        )
        if not items:
            items = "<p>未找到相符的图书，可尝试只输入书名或作者。</p>"
        return f"""
        <div class="search"><h1>检索结果</h1>{self.form(q)}</div>
        <div class="heading"><h2>相关图书</h2><p>共 {len(books)} 条书目</p></div>{items}"""

    def detail(self, book: Book, branch: Branch | None, query: str) -> str:
        suffix = "?q=" + quote(query, safe="")
        choices = "".join(
            f'<a class="{"active" if item == branch else ""}" '
            f'href="/books/{book.id}/{item.id}{suffix}">{item.name}'
            f"<span>{'当前分馆' if item == branch else '查看馆藏 →'}</span></a>"
            for item in self.branches
        )
        holding = ""
        if branch:
            holding = f"""
            <dl class="holding" aria-label="分馆馆藏信息">
              <div><dt>所在分馆</dt><dd>{branch.name}</dd></div>
              <div><dt>索书号</dt><dd class="code">{self.codes[book, branch]}</dd></div>
              <div><dt>馆藏位置</dt><dd>{branch.room}</dd></div>
              <div><dt>流通状态</dt><dd>在架可借</dd></div>
            </dl>"""
        return f"""
        <div class="back"><a href="/search{suffix}">←　返回检索结果</a></div>
        <article class="book">
          {self.cover(book)}
          <div><span class="label">{book.subject}</span><h1>{book.title}</h1>
            <p>{book.author} 著</p><p>{book.publication}</p></div>
        </article>
        <h2 class="where">选择分馆查看馆藏</h2><div class="choices">{choices}</div>
        {holding}"""

    def page(self, path: str, q: str) -> str | None:
        if path == "/":
            title = "馆藏检索"
            body = f"""
            <div class="intro">
              <h1>馆藏检索</h1>
              <p>查找图书，了解各分馆的馆藏与在架情况。</p>{self.form()}
              <div class="shelf" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
            </div>
            <div class="heading"><h2>检索说明</h2></div>
            <p class="instructions">可按完整书名、部分书名或作者姓名检索。同名图书请核对作者和出版年份，<br>进入书目后选择分馆查看索书号。</p>"""
        elif path == "/search":
            title, body = "检索结果", self.results(q)
        elif match := re.fullmatch(r"/books/(\d+)(?:/([a-z]+))?", path):
            book = next((b for b in self.books if b.id == match[1]), None)
            branch = next((b for b in self.branches if b.id == match[2]), None)
            if not book or (match[2] and not branch):
                return None
            title = book.title + " · " + (branch.name if branch else "书目详情")
            body = self.detail(book, branch, q)
        else:
            return None
        return f"""<!doctype html><html lang="zh-CN"><head>
          <meta charset="utf-8"><title>{title} · 南岸图书馆</title>
          <meta name="viewport" content="width=device-width,initial-scale=1">
          <link rel="icon" href="data:,"><style>{self.css}</style></head><body>
          <header><div class="wrap">
            <div class="logo"><div class="mark" aria-hidden="true"><i></i><i></i><i></i></div>南岸图书馆</div>
            <div class="system">馆藏服务</div><span class="sandbox">模拟站点</span>
          </div></header>
          <main class="wrap">{body}</main>
          <footer class="wrap"><span>南岸图书馆 · 馆藏服务</span><span>演示书目与分馆均为虚构</span></footer>
        </body></html>"""
