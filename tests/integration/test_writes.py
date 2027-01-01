"""Dispatch real actions in Chromium, then lose the response at controlled boundaries."""

import pytest
from playwright.async_api import Locator
from playwright.async_api import TimeoutError as PlaywrightTimeout

from webpilot.agent.local import LocalPlanner
from webpilot.agent.loop import AgentLoop, Events
from webpilot.browser.session import open_session
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.lab.intent import prepare_request
from webpilot.lab.world import make_world
from webpilot.models import Action, Budget, RunRequest, Status
from webpilot.runtime import PlaywrightEnv

pytestmark = pytest.mark.browser


class Log(Events):
    def __init__(self):
        self.steps = []

    async def completed(self, step, metrics):
        self.steps.append(step)


def request(case="lantern", **options):
    return prepare_request(RunRequest(scenario=case, record=False, **options))


async def act(session, name, tool="click", value=""):
    obs = await session.observe(session.request.goal)
    (target,) = [e.id for e in obs.elements if e.name == name]
    return await session.execute(Action(tool=tool, target=target, value=value), obs)


@pytest.mark.parametrize("submitted", [False, True])
async def test_cheapest_needs_the_submitted_filter_not_an_edited_search_field(browser, submitted):
    req = request("backpack", seed=42)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        assert (await act(session, "搜索装备", "fill", "流岚旅行包")).ok
        assert (await act(session, "搜索")).ok
        assert (await act(session, "搜索装备", "fill", "背包")).ok
        if submitted:
            assert (await act(session, "搜索")).ok
        name = "云杉日行包" if submitted else "流岚旅行包"
        assert (await act(session, name)).ok
        assert (await act(session, "数量", "select", "2")).ok
        result = await act(session, "加入购物袋")
        if submitted:
            assert result.ok and result.effect.status == "confirmed"
            assert await session.page.evaluate("JSON.parse(localStorage.bag)[0].qty") == 2
        else:
            assert not result.ok and result.effect.status == "prevented", result
            assert await session.page.evaluate("localStorage.getItem('bag')") is None


@pytest.mark.parametrize("fault", ["before", "after", "missing"])
async def test_write_is_never_retried_without_evidence(browser, monkeypatch, fault):
    original = Locator.click
    clicks = 0
    injected = False

    async def click(locator, **options):
        nonlocal injected, clicks
        if await locator.get_attribute("id") != "add":
            return await original(locator, **options)
        if options.get("trial"):
            if fault == "before" and not injected:
                injected = True
                raise PlaywrightTimeout("no input dispatched")
            return await original(locator, **options)
        clicks += 1
        await original(locator, **options)
        if not injected:
            injected = True
            if fault == "missing":
                await locator.page.locator("#notice").evaluate("e => e.hidden=true")
            raise PlaywrightTimeout("response lost after dispatch")

    monkeypatch.setattr(Locator, "click", click)
    req = request()
    log = Log()
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        result = await AgentLoop("a" * 32, req, log).drive(PlaywrightEnv(session), LocalPlanner())
        assert injected and clicks == 1
        assert await session.page.evaluate("JSON.parse(localStorage.bag)[0].qty") == 1
        effects = [s.outcome.effect for s in log.steps if s.outcome.effect]
        assert effects[0].interruption == "timeout"
        if fault == "missing":
            assert result.status == Status.UNVERIFIED and result.error_code == "write_unknown"
            assert effects[0].status == "unknown" and not log.steps[-1].replan
            assert (await act(session, "加入购物袋")).code == "precondition" and clicks == 1
        else:
            assert result.status == Status.SUCCEEDED, result.reason
            assert effects[-1].status == "confirmed" and "本次 1 件" in effects[-1].after
            if fault == "before":
                assert len(effects) == 2 and effects[0].status == "not_sent"
                assert result.metrics.replans == 1
            else:
                assert len(effects) == 1 and result.metrics.replans == 0


async def test_duplicate_add_after_reload_and_key_activation_is_prevented(browser):
    req = request()
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.goto(LAB_ORIGIN + "/product/dawn")
        original = await act(session, "加入购物袋", "press", "Enter")
        assert original.ok and original.effect.status == "confirmed"
        await session.page.reload()
        attempt = await act(session, "加入购物袋", "press", "Space")
        assert not attempt.ok and attempt.code == "precondition"
        assert attempt.effect.status == "prevented" and "重复" in attempt.detail
        await session.page.locator("#add").focus()
        obs = await session.observe(req.goal)
        global_press = await session.execute(Action(tool="press", value="Enter"), obs)
        assert global_press.code == "precondition"
        assert await session.page.locator("#count").inner_text() == "1"


@pytest.mark.parametrize(
    ("mode", "label"), [("auto", "优惠码"), ("dom", "输入会员优惠码"), ("ax", "优惠码")]
)
async def test_coupon_must_be_observed_before_writing_and_enter_is_guarded(browser, mode, label):
    req = request("coupon", mode=mode)
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/peak")
        assert (await act(session, "数量", "select", "2")).ok
        blocked = await act(session, "加入购物袋")
        assert "会员指南" in blocked.detail and blocked.effect.status == "prevented"
        assert await page.evaluate("localStorage.getItem('bag')") is None
        await page.goto(LAB_ORIGIN + "/guide")
        await session.observe(req.goal)
        await page.goto(LAB_ORIGIN + "/product/peak")
        assert (await act(session, "数量", "select", "2")).ok
        assert (await act(session, "加入购物袋")).ok
        await page.goto(LAB_ORIGIN + "/bag")
        assert (await act(session, label, "fill", world.coupon)).ok
        used = await act(session, label, "press", "Enter")
        assert used.ok and used.effect.operation == "redeem"
        assert (await act(session, "使用")).effect.status == "prevented"
        assert (await act(session, "移除")).effect.status == "prevented"
        assert (await act(session, "数量", "press", "ArrowUp")).code == "precondition"
        assert await page.locator("#count").inner_text() == "2"


async def ready_to_use_coupon(session):
    page = session.page
    await page.goto(LAB_ORIGIN + "/guide")
    await session.observe(session.request.goal)
    await page.goto(LAB_ORIGIN + "/product/peak")
    assert (await act(session, "数量", "select", "2")).ok
    assert (await act(session, "加入购物袋")).ok
    return page


async def test_fill_only_intent_never_dispatches_a_coupon_submit_event(browser):
    req = RunRequest(
        goal="请把会员指南当前有效的优惠码填入购物袋的输入框，先不要提交。", record=False
    )
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = session.page
        # Simulate a pre-existing basket that is eligible for this coupon.
        await page.goto(LAB_ORIGIN + "/product/peak")
        await page.get_by_label("数量").select_option("2")
        await page.locator("#add").click()
        await page.locator("#go").wait_for()
        await page.goto(LAB_ORIGIN + "/guide")
        await session.observe(req.goal)
        await page.goto(LAB_ORIGIN + "/bag")
        await page.evaluate(
            "()=>{window.submissions=0;document.addEventListener('submit',()=>window.submissions++,true)}"
        )
        assert (await act(session, "优惠码", "fill", world.coupon)).ok
        for name, tool, value in (
            ("使用", "click", ""),
            ("优惠码", "press", "Enter"),
            ("使用", "press", "Space"),
        ):
            outcome = await act(session, name, tool, value)
            assert outcome.code == "precondition" and "未明确授权" in outcome.detail
            assert outcome.effect.operation == "redeem" and outcome.effect.status == "prevented"
        assert await page.evaluate("window.submissions") == 0
        assert await page.evaluate("localStorage.getItem('coupon')") is None
        assert await page.get_by_label("优惠码").input_value() == world.coupon
        # Positive control outside the agent confirms the page itself would accept the code.
        await page.locator("#discount button").click()
        assert await page.evaluate("window.submissions") == 1
        assert await page.evaluate("JSON.parse(localStorage.getItem('coupon'))") == world.coupon


@pytest.mark.parametrize("change", ["product", "same_price", "quantity", "amount", "variant"])
async def test_voucher_does_not_transfer_to_another_basket(browser, change):
    req = request("coupon")
    world = make_world(req.seed).model_copy(deep=True)
    if change == "same_price":
        next(p for p in world.products if p.sku == "pine").price = 219
    async with open_session(browser, Settings(), req, world) as session:
        page = await ready_to_use_coupon(session)
        # Another tab changes the items between adding the poles and using the voucher.
        if change in {"product", "same_price"}:
            await page.evaluate("""() => {
                const rows = JSON.parse(localStorage.bag);
                rows[0].sku = 'pine';
                localStorage.bag = JSON.stringify(rows);
            }""")
        await page.goto(LAB_ORIGIN + "/bag")
        if change == "quantity":
            await page.locator(".item select").evaluate("e => e.value = '1'")
        if change == "amount":
            await page.locator(".total strong").evaluate("e => e.textContent = '¥508'")
        if change == "variant":
            await page.locator(".item p").evaluate("e => e.textContent = '蓝色 · 单价 ¥219'")
        assert await page.locator("#count").inner_text() == "2"
        assert (await act(session, "优惠码", "fill", world.coupon)).ok
        if change == "product":
            outcome = await act(session, "优惠码", "press", "Enter")
        else:
            outcome = await act(session, "使用")
        assert await page.evaluate("localStorage.getItem('coupon')") is None
        assert outcome.code == "precondition" and outcome.effect.status == "prevented"


async def test_bag_rechecks_a_change_in_another_tab_without_overwriting_it(browser):
    req = request("coupon")
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = await ready_to_use_coupon(session)
        await page.goto(LAB_ORIGIN + "/bag")
        assert (await act(session, "优惠码", "fill", world.coupon)).ok
        other = await page.context.new_page()
        await other.goto(LAB_ORIGIN + "/")
        await other.evaluate("""() => {
            const rows = JSON.parse(localStorage.bag);
            rows[0].sku = 'pine';
            localStorage.bag = JSON.stringify(rows);
        }""")
        await page.locator(".item h3").filter(has_text="云杉日行包").wait_for(timeout=3000)
        assert await page.locator("#discount input").input_value() == ""
        assert "重新核对" in await page.locator("#notice").inner_text()
        assert await page.evaluate("JSON.parse(localStorage.bag)[0].sku") == "pine"
        assert await page.evaluate("localStorage.getItem('coupon')") is None


@pytest.mark.parametrize("change", ["on_submit", "on_receipt"])
async def test_coupon_checks_both_dispatch_and_receipt_boundaries(browser, change):
    req = request("coupon")
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = await ready_to_use_coupon(session)
        await page.goto(LAB_ORIGIN + "/bag")
        assert (await act(session, "优惠码", "fill", world.coupon)).ok
        # Simulate the last interval after the browser's final preflight. The
        # second case changes just the receipt while keeping all amounts intact.
        await page.evaluate(
            """before => {
            document.addEventListener('submit', () => {
                if (before) {
                    const rows = JSON.parse(localStorage.bag);
                    rows[0].sku = 'pine';
                    localStorage.bag = JSON.stringify(rows);
                } else {
                    document.querySelector('.item h3').textContent = '云杉日行包';
                }
            }, {capture:before, once:true});
        }""",
            change == "on_submit",
        )
        result = await act(session, "使用")
        code = await page.evaluate("JSON.parse(localStorage.getItem('coupon'))")
        assert code == (None if change == "on_submit" else world.coupon)
        assert result.code == "write_unknown" and result.effect.status == "unknown"
        assert (await act(session, "使用")).effect.status == "prevented"


async def test_reservation_needs_visible_first_choice_rejection(browser):
    req = request("booking")
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.goto(LAB_ORIGIN + "/events/stars")
        assert (await act(session, "周日 19:00")).ok
        assert (await act(session, "确认模拟预约")).code == "precondition"
        assert (await act(session, "预约人数", "select", "2")).ok
        assert (await act(session, "确认模拟预约")).code == "precondition"
        assert await session.page.evaluate("localStorage.getItem('booking')") is None
        assert (await act(session, "周六 19:00")).ok
        rejected = await act(session, "确认模拟预约")
        assert rejected.code == "rejected" and rejected.effect.status == "rejected"
        assert (await act(session, "周日 19:00")).ok
        receipt = await act(session, "确认模拟预约")
        assert receipt.ok and "周日 19:00" in receipt.effect.after


async def test_readback_after_select_rerenders_and_replaces_element(browser):
    req = request("backpack", budget=Budget(action_ms=600))
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/pine")
        await page.locator("#add").click()
        await page.goto(LAB_ORIGIN + "/bag")
        # The user requested an increment, not replacement of an existing line.
        denied = await act(session, "数量", "select", "2")
        assert denied.code == "precondition" and denied.effect.status == "prevented"
        assert await page.locator("select").input_value() == "1"
        # Exercise the same re-render as the historical trace at the readback
        # boundary. The simulated operator changes the value, not the agent.
        obs = await session.observe(req.goal)
        (field,) = [el for el in obs.elements if el.name == "数量"]
        change = Action(tool="select", target=field.id, value="2")
        old = await page.locator("select").element_handle()
        await page.locator("select").select_option(label="2")
        assert not await old.evaluate("e=>e.isConnected")
        await session._read_back(field, obs, change)
        assert await page.locator("select").input_value() == "2"
        await page.set_content("""
          <select aria-label='类型' onchange="this.outerHTML=this.outerHTML.replace('>乙',' selected>乙')">
            <option>甲</option><option>乙</option>
          </select>""")
        generic = await act(session, "类型", "select", "乙")
        assert generic.ok and "回读" in generic.detail


@pytest.mark.parametrize("case", ["compare", "tracking"])
async def test_read_only_goals_never_add_a_product(browser, case):
    req = request(case)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.goto(LAB_ORIGIN + "/product/pine")
        assert (await act(session, "加入购物袋")).effect.status == "prevented"
        assert await session.page.evaluate("localStorage.getItem('bag')") is None


@pytest.mark.parametrize("change", ["before", "trial", "after"])
async def test_changing_visible_price_invalidates_action_or_receipt(browser, monkeypatch, change):
    req = request()
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/dawn")
        obs = await session.observe(req.goal)
        (target,) = [e.id for e in obs.elements if e.name == "加入购物袋"]
        original = Locator.click

        async def modify():
            await page.locator(".details > strong").evaluate("e=>e.innerText='¥999'")

        if change == "before":
            await modify()
        else:

            async def click(locator, **kwargs):
                await original(locator, **kwargs)
                if bool(kwargs.get("trial")) == (change == "trial"):
                    await modify()

            monkeypatch.setattr(Locator, "click", click)
        outcome = await session.execute(Action(tool="click", target=target), obs)
        if change == "after":
            assert outcome.code == "write_unknown" and outcome.effect.status == "unknown"
            assert await page.locator("#count").inner_text() == "1"
        else:
            assert outcome.code == "not_sent" and outcome.effect.status == "not_sent"
            assert await page.evaluate("localStorage.getItem('bag')") is None


@pytest.mark.parametrize("mode", ["dom", "ax", "auto"])
async def test_compare_public_offers_before_any_cheapest_add(browser, mode):
    req = request("backpack", mode=mode)
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/?category=背包")
        await session.observe(req.goal)
        # Both choices fit the budget. Only one satisfies "cheapest".
        candidates = sorted(
            (p for p in world.products if p.category == "背包" and p.stock and p.price <= 500),
            key=lambda p: p.price,
        )
        best, other = candidates[:2]
        await page.goto(f"{LAB_ORIGIN}/product/{other.sku}")
        assert (await act(session, "数量", "select", "2")).ok
        blocked = await act(session, "加入购物袋")
        assert blocked.code == "precondition" and "最低有货单价" in blocked.detail
        await page.goto(f"{LAB_ORIGIN}/product/{best.sku}")
        assert (await act(session, "数量", "select", "2")).ok
        price = page.locator(".details > strong")
        await price.evaluate("el=>el.textContent='¥250'")
        assert (await act(session, "加入购物袋")).code == "precondition"
        assert await page.evaluate("localStorage.getItem('bag')") is None
        await price.evaluate("(el,p)=>el.textContent='¥'+p", best.price)
        assert (await act(session, "加入购物袋")).ok
        assert await page.locator("#count").inner_text() == "2"


async def test_updated_guide_disallows_an_older_still_accepted_code(browser):
    req = request("coupon")
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/guide")
        await session.observe(req.goal)
        await page.locator(".voucher b").evaluate("el=>el.textContent='REVISED'")
        await session.observe(req.goal)
        await page.goto(LAB_ORIGIN + "/product/peak")
        assert (await act(session, "数量", "select", "2")).ok
        assert (await act(session, "加入购物袋")).ok
        await page.goto(LAB_ORIGIN + "/bag")
        assert (await act(session, "优惠码", "fill", world.coupon)).ok
        answer = await act(session, "使用")
        assert answer.code == "precondition" and "最新会员优惠码" in answer.detail
        assert await page.evaluate("localStorage.getItem('coupon')") is None


async def test_a_generic_or_conflicting_alert_after_commit_cannot_authorize_a_retry(
    browser, monkeypatch
):
    req = request()
    original = Locator.click
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/dawn")

        async def submit(el, **kwargs):
            await original(el, **kwargs)
            if not kwargs.get("trial"):
                await page.locator("#notice").evaluate(
                    "n=>{n.className='error'; n.textContent='已超出库存数量'}"
                )
                raise PlaywrightTimeout("response lost")

        monkeypatch.setattr(Locator, "click", submit)
        result = await act(session, "加入购物袋")
        assert result.code == "write_unknown"
        assert (await act(session, "加入购物袋")).effect.status == "prevented"
        assert await page.locator("#count").inner_text() == "1"


async def test_existing_error_does_not_turn_a_verified_field_correction_into_rejection(browser):
    req = request("tracking")
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.goto(LAB_ORIGIN + "/orders")
        assert (await act(session, "订单编号", "fill", "QY-0000")).ok
        assert (await act(session, "查询物流")).code == "rejected"
        fixed = await act(session, "订单编号", "fill", "QY-1042")
        assert fixed.ok and "回读" in fixed.detail
        assert (await act(session, "查询物流")).ok
