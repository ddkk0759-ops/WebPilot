"""Prove the order boundary at the response, observation, verifier and replay."""

import asyncio
import io
import zipfile

import pytest
from playwright.async_api import expect

from webpilot.agent.delivery import delivery_answer, delivery_hint
from webpilot.browser.session import open_session
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.lab.delivery import LABELS
from webpilot.lab.intent import parse_goal
from webpilot.lab.receipt import read_receipt
from webpilot.lab.verify import verify
from webpilot.lab.world import make_world
from webpilot.models import Mode, RunRequest, Status
from webpilot.runtime import run
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import export

pytestmark = pytest.mark.browser
GOAL = "只查订单 QY-1042 的物流状态，别显示取件码。"


@pytest.mark.parametrize("mode", [Mode.AUTO, Mode.DOM, Mode.AX, Mode.FUSION])
@pytest.mark.parametrize("goal", [GOAL, "看看 QY-2208 什么时候到", "QY-3715 取件码是多少？"])
async def test_lookup_does_not_distribute_other_fields_or_orders(browser, mode, goal, tmp_path):
    journal = Journal(tmp_path)
    task = RunRequest(goal=goal, mode=mode, seed=42, record=True)
    want = parse_goal(goal)
    world = make_world(task.seed)
    order = world.order(want.order)
    view = journal.create(task)
    journal.transition(view.id, Status.RUNNING)
    result = await run(
        task,
        settings=Settings(),
        browser=browser,
        run_id=view.id,
        events=Recorder(journal, view.id),
    )
    journal.finish(result)
    assert result.status == Status.SUCCEEDED, (result.reason, result.answer)
    assert result.check.independent and result.check.assessment.commits == 0
    (key,) = want.delivery
    assert LABELS[key] in result.answer and getattr(order, key) in result.answer
    assert result.check.evidence == [
        want.order,
        ("取件码 " if key == "pickup" else "") + getattr(order, key),
    ]
    view, steps = journal.archive(view.id)
    obs = steps[-1].observation
    assert delivery_answer(want, obs) == result.answer
    hint = delivery_hint(goal, obs)
    assert result.answer in hint
    html = export(journal, view.id, "html").decode()
    with zipfile.ZipFile(io.BytesIO(export(journal, view.id, "zip"))) as report:
        assert all(f"frames/{step.index:03}.jpg" in report.namelist() for step in steps)
        metadata = report.read("trace.jsonl").decode() + report.read("run.json").decode()
    for field, label in LABELS.items():
        if field != key:
            assert label not in obs.text + obs.ax + hint + result.answer
            assert getattr(order, field) not in metadata
    for other in world.orders:
        if other.number != order.number:
            assert other.number not in html and other.number not in metadata
        if other.number != order.number or key != "pickup":
            assert other.pickup not in metadata and other.pickup not in html


@pytest.mark.parametrize(
    ("goal", "keys"),
    [
        (GOAL, {"state"}),
        ("查订单QY-1042的物流", {"state", "date"}),
        ("查订单QY-1042的预计送达日期和取件码", {"date", "pickup"}),
        ("加购青湖水壶", set()),
    ],
)
async def test_only_one_authorized_order_and_requested_keys_can_reach_chromium(browser, goal, keys):
    req = RunRequest(goal=goal, seed=42, record=False)
    world = make_world(req.seed)
    async with open_session(browser, Settings(), req, world) as session:
        page = session.page
        assert "orders" not in await page.locator("#world").text_content()
        assert "QY-1042" not in await page.content()
        await page.goto(LAB_ORIGIN + "/orders")
        for order in world.orders:
            payload, cache = await page.evaluate(
                """async number => {
                    const r = await fetch("/delivery", {headers: {"X-Order-Number": number}});
                    return [await r.json(), r.headers.get("cache-control")];
                }""",
                order.number,
            )
            assert cache == "no-store"
            if keys and order.number == "QY-1042":
                assert payload == order.model_dump(include={"number", *keys})
            else:
                assert payload == {}


async def test_changing_number_while_response_in_flight_discards_it_and_clears_previous(browser):
    req = RunRequest(goal=GOAL, seed=42, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/orders")
        field = page.get_by_role("textbox")
        button = page.get_by_role("button", name="查询物流")
        await field.fill("QY-1042")
        await button.click()
        await expect(page.locator(".shipment")).to_have_count(1)
        await field.fill("QY-2208")
        await expect(page.locator(".shipment")).to_have_count(0)
        started, release = asyncio.Event(), asyncio.Event()

        async def hold(route):
            started.set()
            await release.wait()
            await route.fallback()

        await page.route("**/delivery", hold)
        await field.fill("QY-1042")
        await button.click()
        try:
            await asyncio.wait_for(started.wait(), 4)
            await field.fill("QY-3715")
            async with page.expect_response("**/delivery") as response:
                release.set()
            await (await response.value).finished()
            await page.evaluate(
                "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
            )
        finally:
            release.set()
        await expect(page.locator(".shipment")).to_have_count(0)
        await expect(button).to_be_enabled()
        await button.click()
        await expect(page.locator("#notice")).to_contain_text("未找到")
        assert not (await read_receipt(page)).delivery


async def test_extra_line_and_changed_input_invalidate_an_otherwise_right_answer(browser):
    req = RunRequest(goal=GOAL, seed=42, record=False)
    want = parse_goal(GOAL)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/orders")
        field = page.get_by_role("textbox")
        await field.fill("QY-1042")
        await field.press("Enter")
        await expect(page.locator(".shipment")).to_have_count(1)
        obs = await session.observe(req.goal)
        answer = delivery_answer(want, obs)
        assert answer and (await verify(session, req, obs, answer)).passed
        for patch in [
            {"ax": obs.ax.replace("派送中", "已送达")},
            {"text": obs.text.replace("QY-1042", "QY-3715")},
            {"text": obs.text + "\n取件码\n123456"},
            {"truncated": True},
            {"modal": True},
            {"url": "https://outside.test/orders"},
        ]:
            assert not delivery_answer(want, obs.model_copy(update=patch))
        await field.evaluate("el => { el.value='QY-3715' }")
        changed = await session.observe(req.goal)
        assert not delivery_answer(want, changed)
        assert not (await verify(session, req, changed, answer)).passed
        await field.evaluate("el => { el.value='QY-1042' }")
        await page.locator(".shipment").evaluate(
            """el => el.insertAdjacentHTML('beforeend', '<div class="line">取件码 <b>000000</b></div>')"""
        )
        extra = await session.observe(req.goal)
        assert not delivery_answer(want, extra)
        assert not (await verify(session, req, extra, answer)).passed
