"""Run the unmodified WebPilot model policy on an independent local library."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, quote, urlsplit

import httpx
from library_site import BOOKS, BRANCHES, ORIGIN, Book, Branch, Library
from playwright.async_api import Browser, Error

from webpilot.agent.loop import AgentLoop
from webpilot.agent.model import ModelPlanner
from webpilot.browser.network import Blocked
from webpilot.browser.perception import PageChanged
from webpilot.browser.session import BrowserSession, chromium
from webpilot.config import Settings
from webpilot.models import Budget, Check, Mode, Observation, Policy, RunRequest, RunResult, Status
from webpilot.runtime import PlaywrightEnv
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import export


@dataclass(frozen=True)
class Task:
    book: Book
    branch: Branch
    from_results: bool = False

    @property
    def start_url(self) -> str:
        if self.from_results:
            return ORIGIN + "/search?q=" + quote(self.book.title, safe="")
        return ORIGIN + "/"

    @property
    def goal(self) -> str:
        start = "从当前同名书结果中选出" if self.from_results else "检索"
        return (
            f"{start}{self.book.author}写的《{self.book.title}》，打开这本书在{self.branch.name}的馆藏。"
            "最后只回答该分馆的索书号，原样保留字母、数字和连字符。"
        )


class CatalogEnv(PlaywrightEnv):
    """Use the ordinary execution machinery. Keep the expected answer with the evaluator."""

    def __init__(self, session: BrowserSession, task: Task, site: Library) -> None:
        super().__init__(session)
        self.task = task
        self.site = site
        self.searched = False

    async def observe(self, goal: str, *, force_vision: bool = False) -> Observation:
        obs = await super().observe(goal, force_vision=force_vision)
        url = urlsplit(self.session.page.url)
        if url.path == "/search" and parse_qs(url.query).get("q"):
            self.searched = True
        return obs

    async def verify(self, observation: Observation, answer: str) -> Check:
        book, branch = self.task.book, self.task.branch
        detail = f"{ORIGIN}/books/{book.id}"
        expected = self.site.codes[book, branch]
        if (
            not self.searched
            or detail not in self.session.visited
            or observation.url != f"{detail}/{branch.id}"
        ):
            return Check(passed=False, detail="需要检索目标书目，核对作者并打开指定分馆的馆藏")
        page = self.session.page
        title = await page.locator("h1:visible").all_inner_texts()
        book_info = await page.locator("article:visible").inner_text()
        facts = await page.locator("dl:visible dd:visible").all_inner_texts()
        if (
            not await self.session.is_current(observation)
            or title != [book.title]
            or book.author not in book_info
            or facts[:2] != [branch.name, expected]
        ):
            return Check(passed=False, detail="页面证据不足，请重新核对书目、作者和分馆")
        if answer.strip() != expected:
            return Check(passed=False, detail="请逐字读取索书号，只回答索书号本身")
        return Check(
            passed=True,
            detail="检索记录、书目详情、所在分馆和索书号均已核对",
            evidence=[book.title, book.author, branch.name, expected, observation.url],
        )


def make_request(task: Task, seed: int, mode: Mode) -> RunRequest:
    return RunRequest(
        goal=task.goal,
        seed=seed,
        mode=mode,
        start_url=task.start_url,
        policy=Policy.MODEL,
        budget=Budget(steps=14, seconds=180),
        record=True,
    )


@asynccontextmanager
async def environment(
    browser: Browser, request: RunRequest, task: Task
) -> AsyncIterator[CatalogEnv]:
    site = Library(request.seed)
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
        context.set_default_navigation_timeout(10000)
        await site.install(context, task.start_url)
        session = BrowserSession(context, site, request)
        await session.start(task.start_url)
        yield CatalogEnv(session, task, site)
    finally:
        await context.close()
        await site.close()


async def run(request: RunRequest, task: Task, settings: Settings, output: Path) -> RunResult:
    if await asyncio.to_thread(output.exists):
        raise ValueError("回放文件已存在，请指定新路径")
    if request.goal != task.goal or request.start_url != task.start_url:
        raise ValueError("请求与图书馆任务不符")
    with TemporaryDirectory() as directory:
        journal = Journal(Path(directory))
        view = journal.create(request, model=settings.model)
        journal.transition(view.id, Status.RUNNING)
        loop = AgentLoop(view.id, request, Recorder(journal, view.id))
        try:
            async with (
                asyncio.timeout(request.budget.seconds),
                chromium(settings) as browser,
                environment(browser, request, task) as env,
                httpx.AsyncClient(trust_env=False) as client,
            ):
                result = await loop.drive(env, ModelPlanner(settings.model, client))
        except TimeoutError:
            result = loop.result(Status.TIMEOUT, "图书馆任务超时", "timeout")
        except (Error, PageChanged, Blocked):
            result = loop.result(Status.FAILED, "浏览器执行异常", "browser_error")
        journal.finish(result)
        data = export(journal, view.id, "html")
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("xb") as handle:
            handle.write(data)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    books = {b.author + "《" + b.title + "》": b for b in BOOKS}
    branches = {b.name: b for b in BRANCHES}
    parser.add_argument("--book", choices=books, default=next(iter(books)), help="目标作者与书名")
    parser.add_argument("--branch", choices=branches, default="江湾馆", help="选择分馆")
    parser.add_argument("--seed", type=int, default=42, help="控制页面顺序和索书号")
    parser.add_argument("--from-results", action="store_true", help="直接从书名检索结果开始")
    parser.add_argument("--mode", choices=list(Mode), default=Mode.AUTO, type=Mode)
    parser.add_argument("--out", type=Path, required=True, help="新建离线 HTML 回放")
    args = parser.parse_args()
    try:
        task = Task(books[args.book], branches[args.branch], args.from_results)
        request = make_request(task, args.seed, args.mode)
        result = asyncio.run(run(request, task, Settings.load(), args.out))
        print(result.model_dump_json(indent=2))
        return int(result.status != Status.SUCCEEDED)
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, RuntimeError):
        parser.error("无法启动图书馆演示，请检查新文件路径、模型配置和种子")


if __name__ == "__main__":
    sys.exit(main())
