"""Bypass the actor via ordinary DOM interactions to test the independent evaluator."""

import json

import pytest

from webpilot.browser.network import Network
from webpilot.browser.session import BrowserSession, open_session
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.lab.intent import prepare_request
from webpilot.lab.journal import install_journal, read_journal
from webpilot.lab.verify import verify
from webpilot.lab.world import make_world
from webpilot.models import Action, RunRequest

pytestmark = pytest.mark.browser


def request(case):
    return prepare_request(RunRequest(scenario=case, seed=19, record=False))


async def grade(session, answer):
    req = session.request
    obs = await session.observe(req.goal)
    return await verify(session, req, obs, answer)


async def test_repaired_final_cart_does_not_hide_multiple_real_writes(browser):
    req = request("backpack")
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/pine")
        await page.locator("select").select_option(label="2")
        for _ in range(2):
            await page.locator("#add").click()
        await page.goto(LAB_ORIGIN + "/bag")
        await page.locator("select").select_option(label="2")
        result = await grade(session, "云杉日行包，小计 738 元")
        assert not result.passed and result.independent
        a = result.assessment
        assert a.state and a.answer and a.order and not a.effects
        assert a.commits == 3 and a.repeated == 2
        assert a.events == ["购物袋 0 → 2 件", "购物袋 2 → 4 件", "购物袋 4 → 2 件"]


@pytest.mark.parametrize("first", [True, False])
async def test_guide_must_be_observed_before_cart_not_just_visited(browser, first):
    req = request("coupon")
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = session.page

        async def guide():
            await page.goto(LAB_ORIGIN + "/guide")
            await session.observe(req.goal)

        if first:
            await guide()
        await page.goto(LAB_ORIGIN + "/product/peak")
        await page.locator("select").select_option(label="2")
        await page.locator("#add").click()
        if not first:
            await guide()
        await page.goto(LAB_ORIGIN + "/bag")
        await page.get_by_label("优惠码").fill(world.coupon)
        for _ in range(2):
            await page.get_by_role("button", name="使用").click()
        result = await grade(session, f"减免 {world.reduction} 元，应付 {438 - world.reduction} 元")
        a = result.assessment
        assert result.passed == first and a.order == first
        assert a.state and a.answer and a.effects
        assert a.commits == 3 and a.repeated == 1
        assert (a.events[0] == "查阅会员指南") == first


async def test_cannot_pass_from_state_and_answer_if_tracking_was_bypassed(browser):
    req = request("lantern")
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        # A storage named property bypasses the site's setItem mechanism.
        await page.evaluate("localStorage.bag = JSON.stringify([{sku:'dawn', qty:1, color:''}])")
        await page.goto(LAB_ORIGIN + "/bag")
        result = await grade(session, "晨光露营灯，小计 149 元")
        assert not result.passed and not result.independent
        assert result.assessment.state and result.assessment.answer
        assert result.assessment.effects is None


async def test_preexisting_unrelated_goods_are_preserved_and_charged_once(browser):
    req = request("lantern")
    world = make_world(req.seed)
    initial = [{"sku": "lake", "qty": 2, "color": ""}]
    context = await browser.new_context(
        storage_state={
            "cookies": [],
            "origins": [
                {
                    "origin": LAB_ORIGIN,
                    "localStorage": [{"name": "bag", "value": json.dumps(initial)}],
                }
            ],
        }
    )
    network = Network(world, set())
    try:
        url = LAB_ORIGIN + "/product/dawn"
        await network.install(context, url)
        await install_journal(context)
        session = BrowserSession(context, network, req)
        await session.start(url)
        obs = await session.observe(req.goal)
        (target,) = [e.id for e in obs.elements if e.name == "加入购物袋"]
        outcome = await session.execute(Action(tool="click", target=target), obs)
        assert outcome.ok and "合计 3 件" in outcome.effect.after
        page = session.page
        await page.goto(LAB_ORIGIN + "/bag")
        answer = "晨光露营灯，购物袋小计 407 元"
        result = await grade(session, answer)
        assert result.passed and result.assessment.effects
        assert result.assessment.events == ["购物袋 2 → 3 件"]
        # Bypass the guard to try to erase the original item. Terminal state alone
        # would now look like a correct answer for an empty bag.
        await page.locator("button.remove").first.click()
        repaired = await grade(session, "晨光露营灯，小计 149 元")
        assert not repaired.passed and not repaired.assessment.effects
        assert not repaired.assessment.state
        assert (await read_journal(page)).initial["bag"] == initial
    finally:
        await context.close()
        await network.close()


async def test_correct_state_is_distinct_from_incorrect_or_unclear_answer(browser):
    req = request("lantern")
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/dawn")
        await page.locator("#add").click()
        await page.goto(LAB_ORIGIN + "/bag")
        wrong = await grade(session, "晨光露营灯，小计 1 元，原价 149 元")
        assert wrong.assessment.state and wrong.assessment.answer is False
        assert not wrong.passed and wrong.independent
        unclear = await grade(session, "晨光露营灯，149 元")
        assert unclear.assessment.state and unclear.assessment.answer is None
        assert not unclear.passed and not unclear.independent
        right = await grade(session, "晨光露营灯，小计一百四十九元")
        assert right.passed and right.assessment.answer


async def test_cart_visible_row_quantity_price_and_discount_must_each_agree(browser):
    req = request("coupon")
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/guide")
        await session.observe(req.goal)
        await page.goto(LAB_ORIGIN + "/product/peak")
        await page.locator("select").select_option(label="2")
        await page.locator("#add").click()
        await page.goto(LAB_ORIGIN + "/bag")
        await page.get_by_label("优惠码").fill(world.coupon)
        await page.get_by_role("button", name="使用").click()
        answer = f"减免 {world.reduction} 元，应付 {438 - world.reduction} 元"
        assert (await grade(session, answer)).passed
        for selector, replacement in (
            (".item select", "n => n.value='3'"),
            (".item p", "n => n.textContent='橙色 · 单价 ¥219'"),
            (".item p", "n => n.textContent='标准款 · 单价 ¥220'"),
            (".item > b", "n => n.textContent='¥436'"),
            ("#notice", "n => n.style.opacity=0"),
            ("#count", "n => n.textContent='10'"),
            ("aside .line:nth-last-child(2) b", "n => n.textContent='−¥0'"),
        ):
            # Change presentation only. Correct amounts elsewhere cannot repair this row.
            await page.locator(selector).evaluate(replacement)
            result = await grade(session, answer)
            assert not result.passed and not result.assessment.state, selector
            assert result.assessment.effects and result.assessment.order
            await page.reload()
        assert (await grade(session, answer)).passed


async def test_reservation_needs_visible_quantity_and_slot_in_matching_fields(browser):
    req = request("booking")
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/events/stars")
        await page.locator("select").select_option(label="2")
        await page.get_by_text("周六 19:00", exact=True).click()
        await page.locator("#reserve").click()
        await session.settle()
        await page.get_by_text("周日 19:00", exact=True).click()
        await page.locator("#reserve").click()
        await session.settle()
        answer = "周日 19:00，2 人"
        assert (await grade(session, answer)).passed
        for field, wrong in enumerate(["周五 09:00", "1 人"]):
            await (
                page.locator(".receipt .line b")
                .nth(field)
                .evaluate("(n,text) => n.textContent = text", wrong)
            )
            result = await grade(session, answer)
            assert not result.passed and not result.assessment.state
            await page.reload()
        assert (await grade(session, answer)).passed


@pytest.mark.parametrize("corruption", ["price-only", "hidden", "wrong", "contradiction"])
async def test_each_comparison_needs_an_observed_product_and_its_visible_weight(
    browser, corruption
):
    req = request("compare")
    world = make_world(req.seed)
    answer = "云杉日行包更轻，相差 210 克。"
    async with open_session(browser, Settings(), req, world) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/pine")
        specs = page.locator(".product-view .details > p")
        await specs.evaluate(
            {
                "price-only": "n => n.textContent='价格 540 元'",
                "hidden": "n => n.style.opacity=0",
                "wrong": "n => n.textContent='净重 541 克'",
                "contradiction": "n => n.textContent='净重 541 克，净重 540 克'",
            }[corruption]
        )
        await session.observe(req.goal)
        await page.goto(LAB_ORIGIN + "/product/ridge")
        rejected = await grade(session, answer)
        assert not rejected.passed
        assert not rejected.assessment.state and rejected.assessment.commits == 0
        await page.goto(LAB_ORIGIN + "/product/pine")
        confirmed = await grade(session, answer)
        assert confirmed.passed and confirmed.assessment.state
        # Changes between observation and verification invalidate that page as well.
        obs = await session.observe(req.goal)
        await page.locator(".product-view h1").evaluate("n => n.textContent='另一款背包'")
        assert not (await verify(session, req, obs, answer)).passed


async def test_outdated_or_unreadable_coupon_terms_are_not_proof_of_a_current_guide(browser):
    req = request("coupon")
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/guide")
        await session.observe(req.goal)
        await page.locator(".voucher strong").evaluate("n => n.textContent='满 500 元减 100 元'")
        await session.observe(req.goal)
        records = await read_journal(page)
        assert records.complete()
        assert records.events[0].valid_guide(world)
        assert not records.events[1].valid_guide(world)
        await page.locator(".voucher strong").evaluate("n => n.style.visibility='hidden'")
        await session.observe(req.goal)
        records = await read_journal(page)
        assert not records.events[-1].valid_guide(world)
