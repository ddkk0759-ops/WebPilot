"""Exercise a real Chromium and the isolated application, without model calls."""

import asyncio
import io

import pytest
from PIL import Image
from playwright.async_api import Error as PlaywrightError

from webpilot.agent.context import make_context
from webpilot.agent.loop import Events
from webpilot.agent.memory import TraceMemory
from webpilot.browser.network import Blocked
from webpilot.browser.session import open_session
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.lab.scenarios import SCENARIOS
from webpilot.lab.world import make_world
from webpilot.models import Action, Budget, RunRequest, Status, Usage
from webpilot.runtime import run

pytestmark = pytest.mark.browser


class Capture(Events):
    def __init__(self):
        self.steps = []

    async def completed(self, step, metrics):
        self.steps.append(step)


@pytest.mark.parametrize("case", list(SCENARIOS))
async def test_lab_tasks_are_verified_independently_in_real_chromium(browser, case):
    capture = Capture()
    req = RunRequest(scenario=case, seed=13, record=False)
    result = await run(req, browser=browser, settings=Settings(), events=capture)
    assert result.status == Status.SUCCEEDED, result.reason
    assert result.check.passed and result.check.independent and result.check.evidence
    assert result.metrics.steps == len(capture.steps) <= req.budget.steps
    assert all(not item.observation.preview and not item.frame for item in capture.steps)
    assert not browser.contexts and browser.is_connected()
    assert result.metrics.usage.calls == result.metrics.usage.tokens == 0
    assert capture.steps[0].observation.elements[0].name == "知道了"
    assert len(capture.steps[0].observation.elements) == 1
    assert "弹窗已关闭" in capture.steps[0].outcome.detail
    assert "弹窗已关闭" in capture.steps[1].context.text
    if case == "coupon":
        assert any(len(step.observation.tabs) == 2 for step in capture.steps)
        assert any(step.decision.action.tool == "tab" for step in capture.steps)
        assert result.metrics.compressions > 0
        assert make_world(req.seed).coupon in " ".join(result.check.evidence)
    if case == "booking":
        assert result.metrics.replans == 1
        assert any(s.outcome.code == "rejected" and s.replan for s in capture.steps)
        assert "周日" in result.answer
    if case in {"color", "blue"}:
        assert 0 < result.metrics.vision_steps < result.metrics.steps
        assert any(step.observation.image for step in capture.steps)
    if case == "tracking":
        assert make_world(req.seed).order("QY-1042").pickup in result.answer


@pytest.mark.parametrize("mode", ["dom", "ax", "fusion", "vision", "auto"])
async def test_observation_sources_and_numbered_screenshot(browser, mode):
    req = RunRequest(scenario="backpack", mode=mode)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        obs = await session.observe("浏览商店")
        assert bool(obs.text) == (mode != "ax")
        assert bool(obs.ax) == (mode != "dom")
        assert bool(obs.image) == (mode in {"fusion", "vision"})
        assert obs.preview
        with Image.open(io.BytesIO(obs.preview)) as image:
            assert image.size == (1100, 720) and image.format == "JPEG"
        assert not await session.page.locator("#__webpilot_marks").count()
        assert all(el.id == i for i, el in enumerate(obs.elements, 1))
        assert obs.fingerprint and obs.url == LAB_ORIGIN + "/"
        assert "image" not in obs.model_dump() and "preview" not in obs.model_dump()
        assert "ref" not in obs.model_dump()["elements"][0]
        if mode == "vision":
            ctx = make_context("浏览商店", obs, TraceMemory(), 6200, 4)
            assert "截图" in ctx and "装备商店" not in ctx and obs.url not in ctx
        if mode == "auto":
            assert obs.channels == ["dom", "ax"]
            forced = await session.observe("浏览商店", force_vision=True)
            assert forced.image is not None and "vision" in forced.channels
            assert forced.fingerprint == obs.fingerprint


async def test_node_replacement_relocates_without_using_the_previous_index(browser):
    request = RunRequest(goal="打开订单查询", record=False)
    async with open_session(browser, Settings(), request, make_world(42)) as session:
        obs = await session.observe(request.goal)
        original = next(el for el in obs.elements if el.name == "订单查询")
        assert original.ref.startswith("ax:")
        await session.page.locator('a[href="/orders"]').evaluate(
            """el => {
              const extra = document.createElement('button');
              extra.textContent = '新入口';
              el.before(extra);
              el.replaceWith(el.cloneNode(true));
            }"""
        )
        outcome = await session.execute(Action(tool="click", target=original.id), obs)
        assert outcome.ok and outcome.relocated and outcome.changed
        assert session.page.url.endswith("/orders")


async def test_ambiguous_replacement_and_changed_document_prevent_clicks(browser):
    request = RunRequest(goal="定位控件", record=False)
    async with open_session(browser, Settings(), request, make_world(42)) as session:
        obs = await session.observe(request.goal)
        target = next(el for el in obs.elements if el.name == "订单查询")
        move = Action(tool="click", target=target.id)
        await session.page.locator('a[href="/orders"]').evaluate(
            "el => el.replaceWith(el.cloneNode(true), el.cloneNode(true))"
        )
        result = await session.execute(move, obs)
        assert not result.ok and result.code == "stale" and "唯一" in result.detail
        assert session.page.url == LAB_ORIGIN + "/"
        await session.page.goto(LAB_ORIGIN + "/bag")
        result = await session.execute(move, obs)
        assert not result.ok and result.code == "stale" and "跳转" in result.detail
        assert session.page.url.endswith("/bag")


async def test_action_timeout_recovers_on_next_observation(browser):
    request = RunRequest(goal="定位并恢复", budget=Budget(action_ms=350), record=False)
    async with open_session(browser, Settings(), request, make_world(42)) as session:
        obs = await session.observe(request.goal)
        target = next(el for el in obs.elements if el.name == "订单查询")
        await session.page.evaluate("""() => {
          const cover = document.createElement('div');
          cover.id = 'cover';
          cover.style.cssText = 'position:fixed; inset:0; z-index:100';
          document.body.appendChild(cover);
        }""")
        result = await session.execute(Action(tool="click", target=target.id), obs)
        assert not result.ok and result.code == "action_timeout"
        await session.page.locator("#cover").evaluate("el => el.remove()")
        obs = await session.observe(request.goal, force_vision=True)
        target = next(el for el in obs.elements if el.name == "订单查询")
        recovered = await session.execute(Action(tool="click", target=target.id), obs)
        assert recovered.ok and session.page.url.endswith("/orders")


async def test_history_back_does_not_escape_to_blank(browser):
    req = RunRequest(goal="返回", record=False)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        obs = await session.observe(req.goal)
        attempt = await session.execute(Action(tool="back"), obs)
        assert attempt.code == "stale" and session.page.url == LAB_ORIGIN + "/"
        await session.page.goto(LAB_ORIGIN + "/orders")
        obs = await session.observe(req.goal)
        attempt = await session.execute(Action(tool="back"), obs)
        assert attempt.ok and session.page.url == LAB_ORIGIN + "/"


async def test_strict_page_policy_allows_waiting_for_all_busy_regions(browser):
    req = RunRequest(goal="读取最终状态", record=False)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        page = session.page
        await page.set_content(
            """<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'">
            <main aria-busy="true">处理中</main><aside aria-busy="true"></aside>"""
        )
        await page.evaluate("""() => {
            window.violations = [];
            document.addEventListener('securitypolicyviolation', e => window.violations.push(e.blockedURI));
            requestAnimationFrame(() => {
                document.querySelector('aside').remove();
                requestAnimationFrame(() => {
                    const main = document.querySelector('main');
                    main.textContent = '已就绪';
                    main.setAttribute('aria-busy', 'false');
                });
            });
        }""")
        await session.settle()
        assert await page.locator("main").text_content() == "已就绪"
        assert await page.evaluate("window.violations") == []


async def test_sensitive_page_stops_before_image_or_planner(browser):
    req = RunRequest(goal="检查敏感字段", mode="fusion")
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        await session.page.evaluate("""() => {
          const field = document.createElement('input');
          field.type = 'password';
          field.value = 'dummy-secret';
          document.body.appendChild(field);
        }""")
        with pytest.raises(Blocked, match="私密字段"):
            await session.observe(req.goal)


async def test_isolation_and_cross_origin_request_denial(browser):
    req = RunRequest(goal="读取", record=False)
    world = make_world(42)
    async with (
        open_session(browser, Settings(), req, world) as one,
        open_session(browser, Settings(), req, world) as two,
    ):
        await one.page.evaluate("localStorage.setItem('note','first')")
        assert await two.page.evaluate("localStorage.getItem('note')") is None
        # Fetch is rejected by the page's CSP before reaching Playwright's route.
        assert not await one.page.evaluate(
            """() => fetch('https://unlisted.invalid/',{mode:'no-cors'})
                        .then(() => true).catch(() => false)"""
        )
        assert one.page.url == two.page.url == LAB_ORIGIN + "/"
        # A new document navigation independently exercises the route handler.
        tab = await one.context.new_page()
        with pytest.raises(PlaywrightError, match="ERR_BLOCKED_BY_CLIENT"):
            await tab.goto("https://unlisted.invalid/")
        assert one.network.denied >= 1 and two.network.denied == 0
    assert not browser.contexts


class Slow:
    usage = Usage()

    async def decide(self, turn):
        await asyncio.sleep(10)
        raise AssertionError("timeout should cancel the planner")


async def test_wall_clock_limit_closes_its_own_context(browser):
    req = RunRequest(goal="测试超时", budget=Budget(seconds=1), record=False)
    result = await run(req, settings=Settings(), browser=browser, planner=Slow())
    assert result.status == Status.TIMEOUT and result.error_code == "timeout"
    assert result.metrics.elapsed_ms >= 950
    assert browser.is_connected() and not browser.contexts


async def test_no_model_or_page_request_for_unlisted_custom_origin(browser):
    request = RunRequest(goal="读取标题", policy="model", start_url="https://unlisted.invalid")
    result = await run(request, settings=Settings(), browser=browser, planner=Slow())
    assert result.status == Status.FAILED and result.error_code == "blocked"
    assert result.metrics.usage.calls == 0
    assert not browser.contexts


@pytest.mark.model
async def test_configured_model_receives_visual_observations(browser):
    result = await run(RunRequest(scenario="color", policy="model", record=False), browser=browser)
    assert result.status == Status.SUCCEEDED, result.reason
    assert result.check.independent
    assert result.metrics.usage.calls > 0
    assert result.metrics.usage.images > 0
    assert result.metrics.usage.tokens > 0
