"""An infeasible request is still unfinished. The audit explains a no-write stop."""

import pytest
from playwright.async_api import Locator

from webpilot.config import Settings
from webpilot.models import Action, Decision, RunRequest, Status, Usage
from webpilot.runtime import run

pytestmark = pytest.mark.browser


@pytest.mark.parametrize(
    ("goal", "obstacle"),
    [
        ("把两件青湖水壶加购，合计低于258元", "超出预算"),
        ("加购最便宜的有货背包，单价不超过100元", "背包都超出预算"),
        ("将一件蕨谷越野包加入购物袋", "已售罄"),
        ("先查会员指南的优惠码，将一件岩脊登山杖加购并使用该码", "未达到用券门槛"),
        ("预约两人参加山野观星，只选周六 19:00", "未授权备选"),
    ],
)
async def test_supported_stop_is_explained_without_counting_it_as_success(browser, goal, obstacle):
    result = await run(RunRequest(goal=goal, record=False), settings=Settings(), browser=browser)
    assert result.status == Status.FAILED and result.error_code == "stopped", result
    assert result.check and not result.check.passed and not result.answer
    a = result.check.assessment
    assert a.order and a.effects and not a.state and a.answer is None
    assert a.commits == 0 and obstacle in a.stop_reason


async def test_dropping_an_achievable_task_gets_no_supported_stop(browser):
    class Quit:
        usage = Usage()

        async def decide(self, turn):
            return Decision(intent="放弃", action=Action(tool="stop", value="价格过高"))

    result = await run(
        RunRequest(scenario="backpack", record=False),
        settings=Settings(),
        browser=browser,
        planner=Quit(),
    )
    assert result.status == Status.FAILED and result.check and result.error_code == "stopped"
    assert result.check.assessment.commits == 0 and not result.check.assessment.stop_reason


async def test_unknown_write_stays_unknown_despite_post_run_history(browser, monkeypatch):
    click = Locator.click
    attempts = 0

    async def hide_notice(el, **options):
        nonlocal attempts
        is_add = await el.get_attribute("id") == "add"
        await click(el, **options)
        if is_add and not options.get("trial"):
            attempts += 1
            await el.page.locator("#notice").evaluate("n => n.hidden=true")

    monkeypatch.setattr(Locator, "click", hide_notice)
    result = await run(
        RunRequest(scenario="lantern", record=False), settings=Settings(), browser=browser
    )
    assert attempts == 1 and result.status == Status.UNVERIFIED
    assert result.error_code == "write_unknown" and not result.check.passed
    a = result.check.assessment
    assert a.commits == 1 and a.effects and not a.stop_reason
    assert a.answer is None and not result.answer
