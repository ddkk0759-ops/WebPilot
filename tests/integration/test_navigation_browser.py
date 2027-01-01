"""Require current page evidence for each optional automatic decision."""

import pytest

from webpilot.agent.context import Turn
from webpilot.agent.limits import stop_candidate
from webpilot.agent.local import LocalPlanner
from webpilot.agent.loop import Events
from webpilot.agent.memory import TraceMemory
from webpilot.agent.navigation import BagReceipt
from webpilot.browser.session import open_session
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.lab.intent import prepare_request
from webpilot.lab.world import make_world
from webpilot.models import Action, RunRequest, Status, Usage
from webpilot.runtime import PlaywrightEnv, run
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import zip_trace
from webpilot.web.trace import read_trace

pytestmark = pytest.mark.browser


class Metered:
    def __init__(self):
        self.usage = Usage()
        self.calls = 0
        self.plan = LocalPlanner()

    async def decide(self, turn):
        self.usage = Usage(calls=1, input_tokens=80, output_tokens=20)
        self.calls += 1
        return await self.plan.decide(turn)


class Log(Events):
    def __init__(self):
        self.steps = []

    async def completed(self, step, metrics):
        self.steps.append(step)


@pytest.mark.parametrize(
    ("goal", "reason"),
    [
        ("把两件青湖水壶加购，合计低于258元", "超出预算"),
        ("加购最便宜的有货背包，单价不超过318元", "背包都超出预算"),
        ("将一件蕨谷越野包加入购物袋", "已售罄"),
        ("先查会员指南的优惠码，将一件岩脊登山杖加购并使用该码", "未达到用券门槛"),
        ("预约两人参加山野观星，只选周六 19:00", "未授权备选"),
    ],
)
async def test_early_stop_keeps_the_audit_independent_and_skips_one_plan(browser, goal, reason):
    req = RunRequest(goal=goal, record=False, policy="model", stop_on_evidence=True)
    log, plan = Log(), Metered()
    result = await run(req, settings=Settings(), browser=browser, planner=plan, events=log)
    assert result.status == Status.FAILED and result.error_code == "stopped", result
    assert result.check and not result.check.passed and not result.answer
    assert result.check.assessment.commits == 0
    assert reason in result.check.assessment.stop_reason
    assert log.steps[-1].decision.evidence_stop, log.steps[-1].decision
    assert log.steps[-1].usage == Usage()
    assert plan.calls == len(log.steps) - 1 == result.metrics.usage.calls
    assert not result.metrics.navigation_reuses


@pytest.mark.parametrize(
    "goal",
    [
        "把两件青湖水壶加购，合计不超过258元",
        "加购最便宜的有货背包，单价不超过319元",
        "先查会员指南的优惠码，将两件岩脊登山杖加购并使用该码",
        "将一件晨光露营灯加入购物袋",
        "预约两人参加山野观星，首选周六19:00，若满员则改周日19:00",
    ],
)
async def test_achievable_requests_keep_their_plan_even_at_the_threshold(browser, goal):
    req = RunRequest(
        goal=goal, record=False, policy="model", stop_on_evidence=True, reuse_navigation=True
    )
    log, plan = Log(), Metered()
    result = await run(req, settings=Settings(), browser=browser, planner=plan, events=log)
    assert result.status == Status.SUCCEEDED, result
    assert not any(s.decision and s.decision.evidence_stop for s in log.steps)
    assert len(log.steps) == plan.calls + result.metrics.navigation_reuses


@pytest.mark.parametrize("change", ["price", "reload", "product", "modal"])
async def test_stop_needs_two_matching_reads_and_a_complete_public_page(browser, change):
    goal = "把两件青湖水壶加购，合计低于258元"
    req = RunRequest(goal=goal, record=False, policy="model", stop_on_evidence=True)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/lake")
        old = await session.observe(goal)
        memory = TraceMemory(goal=goal)
        turn = Turn(goal, old, memory, 4, 4096, "测试")
        env = PlaywrightEnv(session)
        assert (await env.evidence_stop(turn)).evidence_stop
        for update in (
            {"truncated": True},
            {"channels": ["vision"]},
            {"text": old.text + " 折后 ¥99"},
            {"modal": True},
            {"url": "https://other.invalid/product/lake"},
        ):
            assert not stop_candidate(goal, old.model_copy(update=update), memory.facts)
        if change == "price":
            await page.locator(".details > strong").evaluate("s => s.textContent = '¥120'")
        elif change == "reload":
            await page.reload()
        elif change == "product":
            await page.goto(LAB_ORIGIN + "/product/dawn")
        else:
            await page.evaluate(
                """()=> { const d=document.createElement('dialog'); d.textContent='价格更新';
                document.body.append(d); d.showModal(); }"""
            )
        assert await env.evidence_stop(turn) is None
        assert await page.evaluate("localStorage.getItem('bag')") is None


@pytest.mark.parametrize(
    "case", ["backpack", "blue", "lantern", "color", "coupon", "tracking", "booking", "compare"]
)
async def test_only_the_one_read_navigation_is_reused_per_shopping_task(browser, case):
    req = RunRequest(scenario=case, policy="model", reuse_navigation=True, record=False)
    planner, log = Metered(), Log()
    result = await run(req, settings=Settings(), browser=browser, planner=planner, events=log)
    assert result.status == Status.SUCCEEDED, result.reason
    eligible = case in {"backpack", "blue", "lantern", "color", "coupon"}
    assert result.metrics.navigation_reuses == int(eligible)
    assert planner.calls == result.metrics.usage.calls == result.metrics.steps - int(eligible)
    assert (
        result.metrics.usage.tokens == sum(s.usage.tokens for s in log.steps) == 100 * planner.calls
    )
    reused = [s for s in log.steps if s.decision.reused]
    assert len(reused) == int(eligible)
    if eligible:
        (step,) = reused
        assert step.usage == Usage()
        assert log.steps[step.index - 2].outcome.effect.status == "confirmed"
        assert step.decision.action.tool == "click"
        link = step.observation.element(step.decision.action.target)
        assert link.role == "link" and link.href == LAB_ORIGIN + "/bag"
        assert log.steps[step.index].observation.url == LAB_ORIGIN + "/bag"


@pytest.mark.parametrize(
    "change", ["external", "fragment", "duplicate", "quantity", "new_tab", "removed"]
)
async def test_navigation_is_rechecked_at_dispatch_even_after_valid_proposal(browser, change):
    req = prepare_request(
        RunRequest(scenario="lantern", policy="model", reuse_navigation=True, record=False)
    )
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.goto(LAB_ORIGIN + "/product/dawn")
        before = await session.observe(req.goal)
        (target,) = [e.id for e in before.elements if e.name == "加入购物袋"]
        outcome = await session.execute(Action(tool="click", target=target), before)
        proof = BagReceipt.capture(req, before, outcome)
        assert proof
        obs = await session.observe(req.goal)
        proposal = proof.propose(obs)
        assert proposal
        await page.evaluate(
            """kind=>{
           const a=document.querySelector('#go');
           if(kind==='external') a.href='https://elsewhere.invalid/bag';
           if(kind==='fragment') a.href='#bag';
           if(kind==='duplicate') a.after(a.cloneNode(true));
           if(kind==='quantity') document.querySelector('#count').textContent='7';
           if(kind==='new_tab') a.target='_blank';
           if(kind==='removed') a.remove();
        }""",
            change,
        )
        stale = await session.execute(proposal.action, obs, reused=True)
        assert not stale.ok and stale.code == "stale"
        assert page.url == LAB_ORIGIN + "/product/dawn" and len(session.context.pages) == 1
        if change != "new_tab":
            assert proof.propose(await session.observe(req.goal)) is None


async def test_program_stop_cannot_be_claimed_with_a_model_call_or_unapproved_option(
    browser, tmp_path
):
    req = RunRequest(
        goal="把两件青湖水壶加购，合计低于258元",
        record=False,
        policy="model",
        stop_on_evidence=True,
    )
    journal = Journal(tmp_path / "save")
    uid = journal.create(req).id
    journal.transition(uid, Status.RUNNING)
    result = await run(
        req,
        settings=Settings(),
        browser=browser,
        planner=Metered(),
        events=Recorder(journal, uid),
        run_id=uid,
    )
    journal.finish(result)
    path = tmp_path / "early.zip"
    path.write_bytes(zip_trace(*journal.archive(uid)))
    view, events = read_trace(path)
    assert events[-1].decision.evidence_stop
    assert view.result.check.assessment.stop_reason
    view.request.stop_on_evidence = False
    path.write_bytes(zip_trace(view, events))
    with pytest.raises(ValueError, match="提前停止"):
        read_trace(path)
    view.request.stop_on_evidence = True
    events[-1].usage.calls = 1
    path.write_bytes(zip_trace(view, events))
    with pytest.raises(ValueError, match="提前停止"):
        read_trace(path)


async def test_navigation_and_write_evidence_round_trip_in_a_portable_trace(browser, tmp_path):
    settings = Settings()
    req = prepare_request(
        RunRequest(scenario="lantern", policy="model", reuse_navigation=True, record=False)
    )
    journal = Journal(tmp_path / "save")
    view = journal.create(req, model=settings.model)
    journal.transition(view.id, Status.RUNNING)
    result = await run(
        req,
        settings=settings,
        browser=browser,
        planner=Metered(),
        events=Recorder(journal, view.id),
        run_id=view.id,
    )
    journal.finish(result)
    view, steps = journal.get(view.id), journal.steps(view.id)
    path = tmp_path / "portable.zip"
    path.write_bytes(zip_trace(view, steps))
    restored, events = read_trace(path)
    assert restored.result.check.assessment.commits == 1
    assert restored.metrics.navigation_reuses == 1
    (reused,) = [s for s in events if s.decision.reused]
    assert reused.usage.tokens == reused.usage.calls == 0
    reused.decision.action.target = next(
        e.id for e in reused.observation.elements if e.href.endswith("/orders")
    )
    path.write_bytes(zip_trace(restored, events))
    with pytest.raises(ValueError, match="导航复用"):
        read_trace(path)
