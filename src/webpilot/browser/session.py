"""Isolated Playwright sessions with just-in-time target resolution and postconditions."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from time import perf_counter
from typing import TypeVar

from playwright.async_api import (
    Browser,
    BrowserContext,
    Error,
    Locator,
    Page,
    async_playwright,
)
from playwright.async_api import TimeoutError as PlaywrightTimeout

from webpilot.agent.recovery import needs_field_image
from webpilot.agent.rows import resolved_group
from webpilot.agent.tables import static_table
from webpilot.browser.fields import FieldProbe, unsure
from webpilot.browser.network import Blocked, Network
from webpilot.browser.perception import (
    PageChanged,
    choose_channels,
    compact,
    read_observation,
    screenshot,
)
from webpilot.browser.vision import annotate_colors
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.lab.intent import parse_goal
from webpilot.lab.journal import install_journal, record_observation
from webpilot.lab.world import World
from webpilot.lab.writes import WriteAttempt, WriteGuard, lab_path
from webpilot.models import (
    TARGETED,
    Action,
    Check,
    Element,
    Mode,
    Observation,
    Outcome,
    Policy,
    RunRequest,
    Tab,
    Tool,
    WriteOperation,
)

DANGEROUS = re.compile(
    r"删除|付款|支付|购买|下单|发送|发布|订阅|注销|转账|提交订单|登录|注册|上传|下载|"
    r"\b(?:delete|remove|pay|buy|purchase|place order|send|publish|subscribe|transfer|checkout|"
    r"sign in|log in|sign up|upload|download|confirm order)\b",
    re.I,
)
WRITABLE = {"textbox", "searchbox", "spinbutton", "combobox"}


class RelocationError(ValueError):
    pass


async def _public_notice(page: Page) -> tuple[str, bool]:
    """Read one unambiguous, rendered response and its error flag in the same turn."""
    result = await page.locator("#notice, .receipt").evaluate_all(
        """elements => {
            const shown = el => el.getClientRects().length &&
                el.checkVisibility({opacityProperty: true, visibilityProperty: true});
            const visible = elements.filter(shown);
            if (visible.length !== 1) return null;
            const el = visible[0];
            if ([...el.querySelectorAll("*")].some(item =>
                item.textContent.trim() && !shown(item))) return null;
            return [el.innerText, el.matches("#notice.error")];
        }"""
    )
    if not result or len(result[0]) > 512:
        return "", False
    return compact(result[0], 512), bool(result[1])


def resolve_target(previous: Element, fresh: list[Element]) -> tuple[Element, bool]:
    """A stale index alone never authorizes a second click."""
    same = [e for e in fresh if e.ref == previous.ref and e.signature == previous.signature]
    if len(same) == 1:
        return same[0], False
    matches = [e for e in fresh if e.signature == previous.signature]
    if not previous.name or len(matches) != 1:
        raise RelocationError("原控件已变化，无法唯一重定位，请重新观察")
    return matches[0], True


def enforce_action(action: Action, el: Element, external: bool) -> None:
    if el.sensitive:
        raise Blocked("敏感字段不可操作")
    if el.disabled:
        raise RelocationError("控件当前不可用，请选择其他操作")
    if el.scroll and action.tool != Tool.SCROLL:
        raise RelocationError("这是滚动区域，仅可使用 scroll 操作")
    if el.role == "hover" and action.tool != Tool.HOVER:
        raise RelocationError("该控件只能用 hover 悬停展开，请观察展开后的选项")
    if action.tool == Tool.SCROLL and (not el.scroll or not el.visible):
        raise RelocationError("scroll 的目标必须是当前可见的滚动区域")
    if external and DANGEROUS.search(" ".join([el.name, el.text, el.href])):
        raise Blocked("只读站点禁止账号、下载和有外部影响的操作")
    if (
        external
        and action.tool == Tool.PRESS
        and action.value in {"Enter", "Space"}
        and el.role != "searchbox"
    ):
        raise Blocked("外部站点仅支持在搜索框内按回车")
    if action.tool == Tool.FILL and (el.role not in WRITABLE or el.options):
        raise RelocationError("填写需要文本输入框")
    if action.tool == Tool.SELECT and action.value not in el.options:
        raise RelocationError("选项不存在，请使用下拉框中的准确文字")
    if action.tool == Tool.CHECK and el.role not in {"checkbox", "radio", "switch"}:
        raise RelocationError("勾选需要复选框或单选框")


_Resource = TypeVar("_Resource")


async def _settle(work: Awaitable[_Resource]) -> _Resource:
    """Finish only lifecycle operations, even if shutdown cancels us twice."""
    pending = asyncio.ensure_future(work)
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        # A shield alone would leave a detached child. Join it without
        # forwarding another cancellation or replacing the caller's reason.
        while not pending.done():
            with suppress(asyncio.CancelledError):
                await asyncio.wait({pending})
        if not pending.cancelled():
            pending.exception()
        raise


@asynccontextmanager
async def _owned(
    opening: Awaitable[_Resource], close: Callable[[_Resource], Awaitable[None]]
) -> AsyncIterator[_Resource]:
    """A cancelled opener may have created a live driver before returning its handle."""
    pending = asyncio.ensure_future(opening)
    try:
        yield await _settle(pending)
    finally:
        if not pending.cancelled() and pending.exception() is None:
            await _settle(close(pending.result()))


@asynccontextmanager
async def chromium(settings: Settings) -> AsyncIterator[Browser]:
    async with (
        _owned(async_playwright().start(), lambda driver: driver.stop()) as driver,
        _owned(
            driver.chromium.launch(
                headless=settings.headless,
                args=[
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--disable-sync",
                    "--disable-quic",
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    "--host-resolver-rules=MAP * ~NOTFOUND",
                ],
            ),
            lambda browser: browser.close(),
        ) as browser,
    ):
        yield browser


@asynccontextmanager
async def open_session(
    browser: Browser,
    settings: Settings,
    request: RunRequest,
    world: World | None,
) -> AsyncIterator[BrowserSession]:
    network = Network(
        world,
        settings.allowed_origins,
        trust_fake_ip=settings.trust_fake_ip,
        lookup=parse_goal(request.goal) if world else None,
    )
    start = request.start_url or LAB_ORIGIN + "/"
    async with network_context(browser, network, start, request.budget.action_ms) as context:
        if world is not None:
            await install_journal(context)
        session = BrowserSession(context, network, request)
        await session.start(start)
        yield session


@asynccontextmanager
async def network_context(
    browser: Browser, network: Network, start: str, action_ms: int, *, scripts: bool = True
) -> AsyncIterator[BrowserContext]:
    """Share the normal origin restrictions and resource cleanup with read-only tools."""
    opening = browser.new_context(
        viewport={"width": 1100, "height": 720},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        java_script_enabled=scripts,
        accept_downloads=False,
        service_workers="block",
        reduced_motion="reduce",
        permissions=[],
        color_scheme="light",
    )
    try:
        async with _owned(opening, lambda context: context.close()) as context:
            context.set_default_timeout(action_ms)
            context.set_default_navigation_timeout(max(10000, action_ms))
            await network.install(context, start)
            yield context
    finally:
        await _settle(network.close())


class BrowserSession:
    def __init__(self, context: BrowserContext, network: Network, request: RunRequest) -> None:
        self.context = context
        self.network = network
        self.request = request
        self._pages: dict[Page, int] = {}
        self._current: Page | None = None
        self._visited: set[str] = set()
        self._field = (
            FieldProbe(request.verify_field.model_copy(deep=True)) if request.verify_field else None
        )
        self._writes = WriteGuard(request.goal) if network.world is not None else None
        self.interrupted_write: Outcome | None = None
        self.wait_before_write: Callable[[WriteOperation], Awaitable[bool]] | None = None
        self.confirm_write: Callable[[WriteOperation, str], Awaitable[bool]] | None = None
        self.before_write: Callable[[WriteOperation], None] | None = None
        context.on("page", self._on_page)

    def _on_page(self, page: Page) -> None:
        if page not in self._pages:
            self._pages[page] = len(self._pages) + 1
        self._current = page

    @property
    def visited(self) -> frozenset[str]:
        return frozenset(self._visited)

    @property
    def page(self) -> Page:
        if self._current is None or self._current.is_closed():
            open_pages = [p for p in self._pages if not p.is_closed()]
            if not open_pages:
                raise PageChanged("所有标签页均已关闭")
            self._current = open_pages[-1]
        return self._current

    async def start(self, url: str) -> None:
        page = await self.context.new_page()
        self._on_page(page)
        await page.goto(url, wait_until="domcontentloaded")
        await self.settle()

    async def _tabs(self) -> list[Tab]:
        tabs = []
        for page, i in list(self._pages.items()):
            if not page.is_closed():
                with suppress(Error):
                    tabs.append(
                        Tab(id=i, title=compact(await page.title()), current=page == self.page)
                    )
        return tabs

    async def settle(self) -> None:
        """Wait for load/declared busy states with a deadline, not for network idleness."""
        for _ in range(3):
            page = self.page
            try:
                await page.wait_for_load_state("domcontentloaded")
                if page.url == "about:blank":
                    await page.wait_for_url(
                        lambda url: url != "about:blank", wait_until="domcontentloaded"
                    )
                if len(self.context.pages) > 8:
                    raise Blocked("标签页数量超出限制")
                self.network.require(page.url)
                await page.wait_for_function(
                    """() => !!document.body && !document.querySelector('[aria-busy=true]')""",
                    timeout=min(1900, self.request.budget.action_ms),
                )
                # A document may navigate in the last callback that cleared aria-busy.
                await page.evaluate(
                    "() => new Promise(resolve => requestAnimationFrame(() => resolve(true)))"
                )
                if self.page is page and not page.is_closed():
                    return
            except PlaywrightTimeout:
                if self.page is page and not page.is_closed():
                    return
            except Error:
                if self.page is page and page.is_closed():
                    raise
        raise PageChanged("页面持续变化，请稍后重试")

    async def is_current(self, obs: Observation) -> bool:
        page = self.page
        key = await page.evaluate("() => String(performance.timeOrigin) + location.href")
        return self.page is page and f"{self._pages[page]}:{key}" == obs.page_key

    async def _read(self, *, field: FieldProbe | None = None) -> tuple[Observation, bool]:
        page = self.page
        self.network.require(page.url)
        tabs = await self._tabs()
        obs, canvas = await read_observation(
            page, self.request.mode, tabs, goal=self.request.goal, field=field
        )
        if self.page != page or not obs.url:
            raise PageChanged("采集时切换了标签页")
        obs.page_key = f"{self._pages[page]}:{obs.page_key}"
        return obs, canvas

    async def observe(self, goal: str, *, force_vision: bool = False) -> Observation:
        for attempt in range(3):
            try:
                await self.settle()
                page = self.page
                obs, canvas = await self._read(field=self._field)
                obs.channels, obs.rationale = choose_channels(
                    self.request.mode,
                    goal,
                    obs.elements,
                    obs.text or obs.ax,
                    canvas=canvas,
                    force=force_vision,
                    resolved=resolved_group(goal, obs)
                    if self.request.mode == Mode.AUTO
                    else frozenset(),
                )
                if "vision" not in obs.channels and static_table(obs):
                    obs.rationale = "表头与页面文字相符，当前没有编号控件"
                if (
                    self.request.mode == Mode.AUTO
                    and self.request.policy == Policy.MODEL
                    and "vision" not in obs.channels
                    and needs_field_image(goal, obs)
                ):
                    obs.channels.append("vision")
                    obs.rationale = "文字顺序无法确认字段与值是否同行，补充截图"
                if "vision" in obs.channels:
                    obs.image = await screenshot(page, obs.elements, numbered=True)
                    annotate_colors(obs, goal)
                if self.request.record:
                    obs.preview = obs.image or await screenshot(page, obs.elements, numbered=False)
                if not await self.is_current(obs):
                    raise PageChanged("截图期间发生页面切换")
                if self._writes:
                    self._writes.observe(obs)
                    if lab_path(obs) == "/guide" or lab_path(obs).startswith("/product/"):
                        await record_observation(page)
                self._visited.add(obs.url)
                return obs
            except (Error, PageChanged):
                if attempt == 2:
                    raise
                await asyncio.sleep(0.08)
        raise PageChanged("未能获取稳定页面")

    async def verify_field(self, old: Observation, answer: str) -> Check:
        if not self._field or self.network.world or self.request.verify_field != self._field.query:
            return unsure("没有可用于外部页面的字段核验条件")
        fresh = FieldProbe(self._field.query)
        latest, _ = await self._read(field=fresh)
        if not await self.is_current(latest):
            return unsure("复核字段时页面已发生跳转")
        return self._field.check(old, fresh, answer)

    async def reread_for_stop(self, old: Observation) -> Observation | None:
        """Only the same public page and form state can corroborate a proposed stop."""
        return await self._reread(old, frozenset())

    async def reread_for_answer(
        self, old: Observation, confirmed: frozenset[WriteOperation]
    ) -> Observation | None:
        if not self.request.finish_from_receipt or old.channels != ["dom", "ax"]:
            return None
        return await self._reread(old, confirmed)

    async def _reread(
        self, old: Observation, confirmed: frozenset[WriteOperation]
    ) -> Observation | None:
        if not self._writes or not old.page_key or not old.fingerprint:
            return None
        if self._writes.confirmed != confirmed or self._writes.uncertain:
            return None
        await self.settle()
        fresh, _ = await self._read()
        if (
            fresh.page_key != old.page_key
            or fresh.fingerprint != old.fingerprint
            or fresh.tabs != old.tabs
            or not await self.is_current(fresh)
        ):
            return None
        # Only the text and controls are compared. No new screenshot or browser action.
        fresh.channels = ["dom", "ax"]
        return fresh

    def _locator(self, element: Element) -> Locator:
        source, _, ref = element.ref.partition(":")
        if source == "ax" and re.fullmatch(r"(?:f\d+)*e\d+", ref):
            return self.page.get_by_ref(ref)
        if source == "dom" and ref.isdecimal():
            return self.page.locator(f'[data-webpilot-id="{ref}"]')
        raise RelocationError("控件引用无效")

    async def _go_back(self) -> None:
        # history.length includes Chromium's initial about:blank page and forward entries.
        page = self.page
        devtools = await self.context.new_cdp_session(page)
        try:
            history = await devtools.send("Page.getNavigationHistory")
        finally:
            await devtools.detach()
        index = history["currentIndex"]
        if index <= 0 or history["entries"][index - 1]["url"] == "about:blank":
            raise RelocationError("当前标签页没有可返回的站点，请使用页面上的导航链接")
        self.network.require(history["entries"][index - 1]["url"])
        await page.go_back(wait_until="domcontentloaded")

    async def _read_back(self, element: Element, old: Observation, action: Action) -> None:
        # A controlled form may replace the node synchronously while handling its change
        # event. Read the successor rather than waiting for a detached locator.
        fresh, _ = await self._read()
        if fresh.page_key != old.page_key:
            raise RelocationError("核对字段时页面已切换，请重新观察")
        current, _ = resolve_target(element, fresh.elements)
        if current.sensitive:
            raise Blocked("敏感字段不可操作")
        locator = self._locator(current)
        if action.tool == Tool.SELECT:
            if await locator.evaluate("el => el.selectedOptions[0]?.label") != action.value:
                raise RelocationError("下拉框回读不一致")
        elif action.tool == Tool.CHECK:
            if await locator.is_checked() != (action.value != "false"):
                raise RelocationError("勾选状态回读不一致")
        elif await locator.evaluate("el => el.value ?? el.innerText") != action.value:
            raise RelocationError("输入值回读不一致")

    async def _write(
        self,
        attempt: WriteAttempt,
        locator: Locator,
        action: Action,
        old: Observation,
        relocated: bool,
        element: Element,
    ) -> Outcome:
        """Dispatch at most once and reconcile the public receipt even on a lost response."""
        assert self._writes is not None
        effect = attempt.effect
        visual = old.channels == ["vision"]
        approval = ""
        approval_ms = 0
        try:
            while True:
                if action.tool == Tool.CLICK:
                    # The trial can scroll, but never dispatches a click.
                    await locator.click(trial=True)
                fresh, _ = await self._read()
                current, moved = resolve_target(element, fresh.elements)
                if moved or current.disabled or current.sensitive:
                    raise PageChanged("提交前控件已变化")
                if self._writes.prepare(fresh, current, action, visual=visual) != attempt:
                    raise PageChanged("提交前关键字段已变化")
                if not await self.is_current(old):
                    raise PageChanged("提交前页面已切换")
                # A real wait invalidates every check, including a keyboard submit.
                # On the open path the gate never yields, so a new pause cannot
                # interleave with the synchronous marker below.
                if self.wait_before_write and await self.wait_before_write(effect.operation):
                    continue
                if self.request.confirm_writes and not approval:
                    summary = attempt.describe()
                    started = perf_counter()
                    if (
                        not self.confirm_write
                        or not summary
                        or await self.confirm_write(effect.operation, summary) is not True
                    ):
                        return Outcome(
                            ok=False,
                            code="not_sent",
                            detail="没有获得本次确认，未发送操作",
                            effect=effect,
                            relocated=relocated,
                        )
                    # Approval belongs exclusively to this attempt. Re-read after
                    # the human decision, even when the same page is still open.
                    approval = summary
                    approval_ms = round((perf_counter() - started) * 1000)
                    continue
                break
            effect.approval = approval
            effect.approval_ms = approval_ms
            if self.before_write is not None:
                self.before_write(effect.operation)
            attempt.dispatched = True
            if action.tool == Tool.CLICK:
                await locator.click()
            elif action.tool == Tool.PRESS:
                await locator.press(action.value)
            else:
                raise ValueError("不支持该写入动作")
        except PlaywrightTimeout:
            effect.interruption = "timeout"
        except (Error, PageChanged, RelocationError):
            effect.interruption = "page_changed"
        if not attempt.dispatched:
            if effect.interruption == "timeout":
                reason = "确认后复核超时" if approval else "提交前检查超时"
            else:
                reason = "确认后未能核实原页面" if approval else "提交前检查未通过"
            return Outcome(
                ok=False,
                code="not_sent",
                detail=f"{reason}，未发送操作，请重新观察",
                effect=effect,
                relocated=relocated,
            )
        changed: bool | None = None
        for delay in (0, 0.1, 0.25):
            if delay:
                await asyncio.sleep(delay)
            effect.checks += 1
            try:
                await self.settle()
                new, _ = await self._read()
                changed = new.fingerprint != old.fingerprint
                notice, error = await _public_notice(self.page)
                if not await self.is_current(new):
                    raise PageChanged("核对回执时页面已切换")
                if error and notice not in (old.text or old.ax) and attempt.rejected(new, notice):
                    effect.status, effect.after = "rejected", notice
                    return Outcome(
                        ok=False,
                        code="rejected",
                        effect=effect,
                        changed=changed,
                        relocated=relocated,
                        detail="提交未获接受，请核对截图" if visual else effect.after,
                    )
                if not error and (receipt := attempt.receipt(new, notice)):
                    self._writes.confirm(attempt)
                    effect.status, effect.after = "confirmed", receipt
                    detail = (
                        "中断后已回读成功，勿重复提交" if effect.interruption else "已核对操作回执"
                    )
                    if not visual:
                        detail += "，" + receipt
                    return Outcome(
                        ok=True,
                        detail=detail,
                        changed=changed,
                        relocated=relocated,
                        effect=effect,
                    )
            except PlaywrightTimeout:
                effect.interruption = effect.interruption or "timeout"
            except Blocked:
                effect.interruption = effect.interruption or "page_changed"
                break
            except (Error, PageChanged):
                effect.interruption = effect.interruption or "page_changed"
        effect.status = "unknown"
        self._writes.uncertain = True
        return Outcome(
            ok=False,
            code="write_unknown",
            detail="提交可能已生效，未取得可靠回执，已停止以免重复写入",
            changed=changed,
            relocated=relocated,
            effect=effect,
        )

    async def _targeted(
        self, action: Action, old: Observation, *, reused: bool = False
    ) -> bool | Outcome:
        original = old.element(action.target)
        if not original:
            raise RelocationError("编号不在当前页面，请按最新观察选择")
        if old.channels == ["vision"] and (not original.visible or original.disabled):
            raise RelocationError("截图中未显示该编号，请滚动并按最新截图选择")
        fresh, _ = await self._read()
        if fresh.page_key != old.page_key:
            raise RelocationError("页面已跳转，过期操作已取消")
        element, relocated = resolve_target(original, fresh.elements)
        enforce_action(action, element, self.network.world is None)
        locator = self._locator(element)
        if reused and (
            fresh.fingerprint != old.fingerprint
            or not element.visible
            or element.role != "link"
            or element.href != LAB_ORIGIN + "/bag"
            or not await locator.evaluate(
                """el => el.matches('a[href="/bag"]') && !el.target && !el.hasAttribute('download')"""
            )
        ):
            raise RelocationError("页面或购物袋链接已变化，取消复用并重新观察")
        if action.tool == Tool.SCROLL:
            if not element.scroll or not element.scroll.can_move(action.value):
                return Outcome(
                    ok=False, code="precondition", detail="该区域已滚动到边界，请重新观察"
                )
            moved = await locator.evaluate(
                """(el, sign) => {
                    const before = el.scrollTop;
                    el.scrollBy({top:sign * Math.round(el.clientHeight * .75),behavior:'instant'});
                    return before !== el.scrollTop;
                }""",
                1 if action.value == "down" else -1,
            )
            if not moved:
                raise RelocationError("滚动区域未移动，请核对区域与方向")
            return relocated
        if self._writes:
            attempt = self._writes.prepare(
                fresh, element, action, visual=old.channels == ["vision"]
            )
            if isinstance(attempt, Outcome):
                return attempt
            if attempt:
                if (
                    self._writes.prepare(old, original, action, visual=old.channels == ["vision"])
                    != attempt
                ):
                    return Outcome(
                        ok=False,
                        code="not_sent",
                        detail="关键字段已变化，未发送操作，请重新观察",
                        effect=attempt.effect,
                    )
                try:
                    return await self._write(attempt, locator, action, old, relocated, element)
                except asyncio.CancelledError:
                    # The caller's deadline and an explicit cancellation both unwind the
                    # session. Persist the uncertainty, but never delay cancellation to
                    # perform more browser work.
                    if attempt.dispatched:
                        self._writes.uncertain = True
                        self.interrupted_write = Outcome(
                            ok=False,
                            code="write_unknown",
                            detail="提交期间任务中断，操作可能已生效。请核对结果，避免重复提交",
                            effect=attempt.effect.model_copy(
                                update={"status": "unknown", "interruption": "task_ended"}
                            ),
                            relocated=relocated,
                        )
                    raise
        if action.tool == Tool.CLICK:
            if await locator.get_attribute("target") == "_blank":
                async with self.context.expect_page(timeout=self.request.budget.action_ms) as popup:
                    await locator.click()
                self._current = await popup.value
            else:
                await locator.click()
        elif action.tool == Tool.FILL:
            await locator.fill(action.value)
        elif action.tool == Tool.HOVER:
            await locator.hover()
        elif action.tool == Tool.CHECK:
            await locator.set_checked(action.value != "false")
        elif action.tool == Tool.SELECT:
            await locator.select_option(label=action.value)
        elif action.tool == Tool.PRESS:
            await locator.press(action.value)
        if action.tool in {Tool.FILL, Tool.SELECT, Tool.CHECK}:
            await self._read_back(element, old, action)
        return relocated

    async def _scroll(self, action: Action, old: Observation) -> bool | Outcome:
        if action.target is not None:
            return await self._targeted(action, old)
        if not await self.is_current(old):
            raise RelocationError("滚动前页面已切换")
        down = action.value == "down"
        room = old.scroll_y + old.height < old.document_height if down else old.scroll_y > 0
        if not room:
            areas = [
                e
                for e in old.elements
                if e.scroll and e.visible and not e.disabled and e.scroll.can_move(action.value)
            ]
            if len(areas) == 1:
                return await self._targeted(action.model_copy(update={"target": areas[0].id}), old)
            return Outcome(
                ok=False,
                code="precondition",
                detail="多个区域可以滚动，请指定区域编号"
                if areas
                else "已滚动到边界，请核对方向或改用其他操作",
            )
        amount = int(old.height * 0.75) * (1 if down else -1)
        await self.page.evaluate("dy => window.scrollBy({top:dy,behavior:'instant'})", amount)
        return False

    async def execute(self, action: Action, old: Observation, *, reused: bool = False) -> Outcome:
        relocated = False
        denied_before = self.network.denied
        try:
            if reused and (
                action.tool != Tool.CLICK
                or not self.request.reuse_navigation
                or not self._writes
                or "bag_add" not in self._writes.confirmed
                or self._writes.uncertain
            ):
                return Outcome(ok=False, code="precondition", detail="没有可复用的只读导航")
            if action.tool in TARGETED or (action.tool == Tool.PRESS and action.target):
                result = await self._targeted(action, old, reused=reused)
                if isinstance(result, Outcome):
                    return result
                relocated = result
            elif action.tool == Tool.TAB:
                tab = next(
                    (p for p, i in self._pages.items() if i == action.target and not p.is_closed()),
                    None,
                )
                if not tab:
                    raise RelocationError(
                        "没有这个浏览器标签页。tab 只切换已打开的标签页，页面导航链接请用 click"
                    )
                self._current = tab
                await tab.bring_to_front()
            elif action.tool == Tool.BACK:
                await self._go_back()
            elif action.tool == Tool.PRESS:
                if self.network.world is None and action.value != "Escape":
                    raise Blocked("外部站点只允许全局 Escape 键")
                if self._writes and action.value not in {"Escape", "Tab"}:
                    return Outcome(
                        ok=False, code="precondition", detail="请为按键明确指定控件编号，避免误提交"
                    )
                await self.page.keyboard.press(action.value)
            elif action.tool == Tool.SCROLL:
                scroll = await self._scroll(action, old)
                if isinstance(scroll, Outcome):
                    return scroll
                relocated = scroll
            elif action.tool == Tool.WAIT:
                await asyncio.sleep(0.35)
            elif action.tool == Tool.INSPECT:
                if self.request.mode != Mode.AUTO:
                    return Outcome(ok=False, code="mode", detail="当前对照模式不允许切换感知通道")
                return Outcome(ok=True, detail="下一步附带截图重新观察")
            else:
                raise ValueError("非浏览器操作")
            await self.settle()
            new, _ = await self._read()
            changed = new.fingerprint != old.fingerprint
            if reused and new.url != LAB_ORIGIN + "/bag":
                return Outcome(
                    ok=False,
                    code="page_changed",
                    detail="未能确认到达购物袋，请重新观察",
                    changed=changed,
                )
            if self.network.world is not None and action.tool in {Tool.CLICK, Tool.PRESS}:
                alert = await self.page.locator("#notice.error:visible").all_inner_texts()
                if alert:
                    return Outcome(
                        ok=False,
                        detail=compact(alert[0]),
                        code="rejected",
                        relocated=relocated,
                        changed=changed,
                    )
            if not changed and self.network.denied > denied_before:
                return Outcome(
                    ok=False, code="blocked", detail="站点请求已被访问边界拦截", changed=False
                )
            if old.modal and not new.modal and old.channels != ["vision"]:
                detail = "弹窗已关闭，请按最新的控件编号继续原任务"
            elif action.tool in {Tool.FILL, Tool.SELECT, Tool.CHECK}:
                detail = "已回读并核对控件值"
            elif action.tool == Tool.HOVER:
                detail = "悬停后页面已更新，请核对新控件" if changed else "已悬停，页面暂无变化"
            else:
                detail = "已检测到页面变化" if changed else "操作已执行，页面暂无可见变化"
            return Outcome(ok=True, detail=detail, changed=changed, relocated=relocated)
        except RelocationError as exc:
            return Outcome(ok=False, code="stale", detail=str(exc))
        except PlaywrightTimeout:
            return Outcome(ok=False, code="action_timeout", detail="动作超时，重新观察后再决定")
        except (Error, PageChanged):
            return Outcome(
                ok=False, code="page_changed", detail="执行期间页面发生变化，需核查操作结果"
            )
