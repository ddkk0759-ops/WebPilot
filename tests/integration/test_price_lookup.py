"""Price quotes visit the product without changing stock, cart, coupons or reservations."""

import pytest

from webpilot.agent.loop import Events
from webpilot.browser.session import open_session
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.lab.receipt import read_receipt
from webpilot.lab.verify import verify
from webpilot.lab.world import make_world
from webpilot.models import Action, Mode, RunRequest, Status, Tool
from webpilot.runtime import run

pytestmark = pytest.mark.browser


class Capture(Events):
    def __init__(self):
        self.steps = []

    async def completed(self, step, metrics):
        self.steps.append(step)


@pytest.mark.parametrize("mode", [Mode.AUTO, Mode.DOM, Mode.AX, Mode.FUSION])
@pytest.mark.parametrize(
    ("suffix", "expected"),
    [
        ("，合计不超过250元", "超出合计上限 8 元"),
        ("，合计不超过258元", "正好达到合计上限"),
        ("，单价不高于130元", "低于单价上限 1 元"),
        ("", "未加购"),
    ],
)
async def test_quote_runs_in_chromium_with_a_visible_price_and_zero_writes(
    browser, mode, suffix, expected
):
    history = Capture()
    request = RunRequest(goal="只查价：两件青湖水壶" + suffix, mode=mode, seed=13, record=False)
    result = await run(request, browser=browser, settings=Settings(), events=history)
    assert result.status == Status.SUCCEEDED, (result.reason, result.answer)
    assert result.check.passed and result.check.independent and result.check.assessment.commits == 0
    assert result.check.evidence == ["青湖水壶", "单价 ¥129", "2 件合计 ¥258"]
    assert "单价 129 元" in result.answer and "2 件合计 258 元" in result.answer
    assert expected in result.answer and result.metrics.usage.calls == 0
    assert not any(s.outcome.effect for s in history.steps)
    assert history.steps[-1].decision.action.tool == Tool.FINISH
    assert "/product/" in history.steps[-1].observation.url


@pytest.mark.parametrize("seed", [42, 2159, 3107])
@pytest.mark.parametrize("name", ["云杉日行包", "蕨谷越野包", "云岫轻量帐篷"])
async def test_stated_price_comes_from_product_even_for_out_of_stock_items(browser, seed, name):
    req = RunRequest(goal=f"试算三件{name}", seed=seed, record=False)
    result = await run(req, browser=browser, settings=Settings())
    expected = make_world(seed).product(name)
    assert result.status == Status.SUCCEEDED, (result.reason, result.answer)
    assert f"单价 {expected.price} 元" in result.answer
    assert f"合计 {3 * expected.price} 元" in result.answer
    assert ("售罄" in result.answer) == (not expected.stock)
    assert not result.check.assessment.commits


@pytest.mark.parametrize(("tool", "value"), [("click", ""), ("press", "Enter"), ("press", "Space")])
async def test_quote_never_allows_a_planner_to_add_to_the_cart(browser, tool, value):
    req = RunRequest(goal="两件青湖水壶一共多少钱？", seed=42, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.goto(LAB_ORIGIN + "/product/lake")
        obs = await session.observe(req.goal)
        button = next(e.id for e in obs.elements if e.name == "加入购物袋")
        guard = await session.execute(Action(tool=tool, target=button, value=value), obs)
        assert not guard.ok and guard.effect.status == "prevented"
        receipt = await read_receipt(session.page)
        assert receipt.journal.complete()
        assert receipt.journal.initial == receipt.journal.state
        assert not receipt.journal.events


@pytest.mark.parametrize(
    "mutation", ["price", "title", "status", "invisible", "extra", "wrong_product"]
)
async def test_quote_needs_the_current_visible_product_name_and_price(browser, mutation):
    req = RunRequest(goal="两件青湖水壶一共多少钱？", seed=42, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/lake")
        good = await session.observe(req.goal)
        answer = "青湖水壶，单价 129 元，2 件合计 258 元。"
        assert (await verify(session, req, good, answer)).passed
        price = page.locator(".product-view .details > strong")
        if mutation == "price":
            await price.evaluate("e=>e.innerText='¥128'")
        elif mutation == "title":
            await page.locator(".details h1").evaluate("e=>e.innerText='晨光露营灯'")
        elif mutation == "status":
            await page.locator(".details .eyebrow").evaluate("e=>e.innerText='水具 / 售罄'")
        elif mutation == "invisible":
            await price.evaluate("e=>e.style.opacity=0")
        elif mutation == "extra":
            await price.evaluate("e=>e.after(e.cloneNode(true))")
        else:
            await page.goto(LAB_ORIGIN + "/product/dawn")
        current = await session.observe(req.goal)
        assert not (await verify(session, req, current, answer)).passed
        assert not (
            await verify(session, req, current, answer.replace("129", "128").replace("258", "256"))
        ).passed
