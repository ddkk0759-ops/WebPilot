"""Pause during the last browser check, before dispatch, and while awaiting a receipt."""

import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio
from playwright.async_api import Locator

from webpilot import runtime
from webpilot.agent.local import LocalPlanner
from webpilot.config import Settings
from webpilot.models import Action, RunRequest, Status, Tool
from webpilot.service import Approval, Job, Manager
from webpilot.storage import Conflict

pytestmark = pytest.mark.browser


@pytest_asyncio.fixture
async def manager(tmp_path, browser):
    service = Manager(Settings(data_dir=tmp_path, concurrency=1))
    service._browser = browser
    try:
        yield service
    finally:
        await service.close()


def pending_marker(manager):
    with manager.journal.connect() as db:
        return db.execute("SELECT idx,operation FROM pending_writes").fetchone()


async def wait_until(manager, uid, predicate):
    async with asyncio.timeout(16), manager.watch(uid) as signal:
        while True:
            signal.clear()
            live = manager.live(uid)
            if predicate(live):
                return live
            assert not live.run.status.terminal, live.run.result
            await signal.wait()


def pause_during_preflight(manager, monkeypatch, operation):
    initial = Job.wait_before_write
    pause = asyncio.Event()
    dispatch = []
    before = Job.before_write

    async def intercept(job, op):
        if op == operation and not pause.is_set():
            await manager.control(job.uid, "pause")
            pause.set()
        return await initial(job, op)

    def mark(job, op):
        dispatch.append((op, manager.journal.get(job.uid).status))
        before(job, op)
        assert manager.live(job.uid).pending.write.phase == "started"

    monkeypatch.setattr(Job, "wait_before_write", intercept)
    monkeypatch.setattr(Job, "before_write", mark)
    return dispatch


def send_enter(monkeypatch):
    original = LocalPlanner.decide

    async def decide(planner, turn):
        choice = await original(planner, turn)
        target = turn.obs.element(choice.action.target)
        if target and target.name == "加入购物袋":
            choice.action = Action(tool=Tool.PRESS, target=target.id, value="Enter")
        return choice

    monkeypatch.setattr(LocalPlanner, "decide", decide)


async def wait_held(manager, uid, op):
    live = await wait_until(
        manager, uid, lambda v: v.pending and v.pending.write and v.pending.write.phase == "held"
    )
    assert live.run.status == Status.PAUSED and live.pending.write.operation == op
    assert live.pending.index == live.run.metrics.steps + 1
    assert pending_marker(manager) is None
    return live.pending.index


@pytest.mark.parametrize(
    ("scenario", "op", "keyboard"),
    [
        ("lantern", "bag_add", False),
        ("lantern", "bag_add", True),
        ("booking", "reserve", False),
        ("coupon", "redeem", False),
    ],
)
async def test_single_step_after_held_write_runs_only_that_action(
    manager, monkeypatch, scenario, op, keyboard
):
    if keyboard:
        send_enter(monkeypatch)
    dispatch = pause_during_preflight(manager, monkeypatch, op)
    uid = manager.submit(RunRequest(scenario=scenario, record=False)).id
    index = await wait_held(manager, uid, op)
    assert not any(kind == op for kind, _ in dispatch)
    await manager.control(uid, "step")
    one = await wait_until(
        manager, uid, lambda v: v.run.status == Status.PAUSED and v.run.metrics.steps == index
    )
    assert not one.pending and pending_marker(manager) is None
    assert [(k, s) for k, s in dispatch if k == op] == [(op, Status.RUNNING)]
    step = manager.journal.steps(uid)[-1]
    assert step.decision.action.tool == (Tool.PRESS if keyboard else Tool.CLICK)
    assert step.outcome.effect.status in ("confirmed", "rejected")
    await manager.control(uid, "resume")
    await wait_until(manager, uid, lambda v: v.run.status == Status.SUCCEEDED)
    assert all(s == Status.RUNNING for k, s in dispatch)
    assert (
        sum(
            1
            for s in manager.journal.steps(uid)
            if s.outcome.effect
            and s.outcome.effect.operation == op
            and s.outcome.effect.status == "confirmed"
        )
        == 1
    )


@pytest.mark.parametrize("command", ["cancel", "shutdown"])
async def test_ending_a_held_write_never_implies_a_lost_receipt(manager, monkeypatch, command):
    dispatch = pause_during_preflight(manager, monkeypatch, "bag_add")
    uid = manager.submit(RunRequest(scenario="lantern", record=False)).id
    index = await wait_held(manager, uid, "bag_add")
    if command == "cancel":
        await manager.control(uid, "cancel")
    else:
        await manager.close()
    ended = manager.live(uid)
    assert not dispatch and not ended.pending and not pending_marker(manager)
    assert ended.run.status == Status.CANCELLED
    assert not ended.run.result.write_review and ended.run.metrics.steps == index - 1
    assert not manager.journal.recent(needs_review=True)


@pytest.mark.parametrize(
    ("scenario", "op", "keyboard"),
    [
        ("lantern", "bag_add", False),
        ("lantern", "bag_add", True),
        ("booking", "reserve", False),
        ("coupon", "redeem", False),
    ],
)
async def test_resuming_rechecks_changed_fields_before_any_dispatch(
    manager, monkeypatch, scenario, op, keyboard
):
    if keyboard:
        send_enter(monkeypatch)
    dispatch = pause_during_preflight(manager, monkeypatch, op)
    uid = manager.submit(RunRequest(scenario=scenario, record=False)).id
    index = await wait_held(manager, uid, op)
    page = next(
        p
        for c in manager._browser.contexts
        for p in c.pages
        if ("/bag" in p.url if op == "redeem" else "/guide" not in p.url)
    )
    if op == "redeem":
        await page.locator("#discount input").fill("CHANGED")
    elif op == "reserve":
        await page.locator("select").select_option("1")
    else:
        await page.locator("select").select_option("2")
    await manager.control(uid, "step")
    await wait_until(
        manager, uid, lambda v: v.run.status == Status.PAUSED and v.run.metrics.steps == index
    )
    assert not any(kind == op for kind, _ in dispatch)
    assert not pending_marker(manager)
    interrupted = manager.journal.steps(uid)[-1]
    assert interrupted.outcome.code == "not_sent"
    assert interrupted.outcome.effect.status == "not_sent"
    # Waiting longer does not change this decision. A new observation is required.
    await manager.control(uid, "resume")
    ended = await wait_until(manager, uid, lambda v: v.run.status.terminal)
    assert not ended.run.result.write_review
    assert ended.run.status == Status.SUCCEEDED, ended.run.result.reason
    assert all(status == Status.RUNNING for _, status in dispatch)
    assert (
        sum(
            1
            for s in manager.journal.steps(uid)
            if s.outcome.effect
            and s.outcome.effect.operation == op
            and s.outcome.effect.status == "confirmed"
        )
        == 1
    )


@pytest.mark.parametrize("stop", [False, True])
async def test_pause_during_dispatch_keeps_receipt_or_uncertainty(manager, monkeypatch, stop):
    real = Locator.click
    sent = asyncio.Event()
    release = asyncio.Event()
    dispatched = 0

    async def defer_receipt(locator, **opts):
        nonlocal dispatched
        add = not opts.get("trial") and await locator.get_attribute("id") == "add"
        await real(locator, **opts)
        if add:
            dispatched += 1
            sent.set()
            await release.wait()

    monkeypatch.setattr(Locator, "click", defer_receipt)
    uid = manager.submit(RunRequest(scenario="lantern", record=False)).id
    await asyncio.wait_for(sent.wait(), 12)
    await manager.control(uid, "pause")
    pending = manager.live(uid).pending
    assert pending.write.operation == "bag_add" and pending.write.phase == "started"
    index = pending.index
    assert pending_marker(manager)["idx"] == index
    if stop:
        view = await manager.control(uid, "cancel")
        assert view.status == Status.CANCELLED
        assert view.result.write_review.recorded and view.result.write_review.index == index
        assert manager.journal.steps(uid)[-1].outcome.effect.status == "unknown"
    else:
        release.set()
        saved = await wait_until(manager, uid, lambda v: v.run.metrics.steps == index)
        assert not saved.pending and saved.run.status == Status.PAUSED
        assert manager.journal.steps(uid)[-1].outcome.effect.status == "confirmed"
        await manager.control(uid, "resume")
        await wait_until(manager, uid, lambda v: v.run.status == Status.SUCCEEDED)
    assert not pending_marker(manager) and dispatched == 1


async def proposal_for(manager, uid):
    live = await wait_until(
        manager,
        uid,
        lambda v: v.pending and v.pending.write and v.pending.write.phase == "approval",
    )
    assert not pending_marker(manager)
    return Approval(index=live.pending.index, ticket=live.pending.write.ticket)


@pytest.mark.parametrize(
    ("scenario", "change"),
    [
        ("lantern", "quantity"),
        ("lantern", "price"),
        ("lantern", "reload"),
        ("blue", "color"),
        ("booking", "slot"),
        ("coupon", "code"),
    ],
)
async def test_approval_cannot_transfer_to_different_page_values(manager, scenario, change):
    uid = manager.submit(RunRequest(scenario=scenario, confirm_writes=True, record=False)).id
    grant = await proposal_for(manager, uid)
    if change == "code":
        manager.approve(uid, grant)
        grant = await proposal_for(manager, uid)
    page = next(p for ctx in manager._browser.contexts for p in ctx.pages if "/guide" not in p.url)
    if change == "quantity":
        await page.locator("select").select_option("2")
    elif change == "price":
        await page.locator(".details strong").evaluate("el=>el.innerText='¥150'")
    elif change == "reload":
        await page.reload()
    elif change == "color":
        await page.locator('.swatch[aria-pressed="false"]').first.click()
    elif change == "slot":
        await page.get_by_role("button", name="周日 19:00").click()
    else:
        await page.locator("#discount input").fill("CHANGED")
    manager.approve(uid, grant)
    with pytest.raises(Conflict):
        manager.approve(uid, grant)
    await wait_until(manager, uid, lambda v: v.run.metrics.steps >= grant.index)
    stale = manager.journal.steps(uid)[grant.index - 1].outcome
    assert stale.code == "not_sent" and not stale.effect.approval
    assert "未发送" in stale.detail and not pending_marker(manager)
    if change in ("quantity", "color", "slot", "code"):
        current = await proposal_for(manager, uid)
        assert current.ticket != grant.ticket and current.index > grant.index
        with pytest.raises(Conflict):
            manager.approve(uid, grant)
        await manager.control(uid, "cancel")
    assert not any(
        s.outcome.effect and s.outcome.effect.status == "confirmed"
        for s in manager.journal.steps(uid)[grant.index - 1 :]
    )


async def test_confirmation_timeout_invalidates_the_grant_without_a_write(manager, monkeypatch):
    deadline = asyncio.timeout(30)
    monkeypatch.setattr(runtime, "asyncio", SimpleNamespace(timeout=lambda _: deadline))
    uid = manager.submit(RunRequest(scenario="lantern", confirm_writes=True)).id
    grant = await proposal_for(manager, uid)
    deadline.reschedule(asyncio.get_running_loop().time())
    ended = await wait_until(manager, uid, lambda v: v.run.status.terminal)
    assert ended.run.status == Status.TIMEOUT and not ended.pending
    assert "等待确认" in ended.run.result.reason and "未发送" in ended.run.result.reason
    assert not ended.run.result.write_review and not pending_marker(manager)
    assert ended.run.metrics.steps == grant.index - 1
    with pytest.raises(Conflict):
        manager.approve(uid, grant)


@pytest.mark.parametrize("response", [None, False, "no"])
async def test_python_execution_does_not_auto_approve_absent_or_invalid_confirmation(
    browser, response
):
    class Decline:
        async def confirm_write(self, op, summary):
            assert op == "bag_add" and "晨光露营灯" in summary
            return response

    events = runtime.Events()
    if response is not None:
        events.confirm_write = Decline().confirm_write
    result = await runtime.run(
        RunRequest(scenario="lantern", confirm_writes=True, record=False),
        browser=browser,
        events=events,
        settings=Settings(),
    )
    assert result.status != Status.SUCCEEDED
    assert result.check.assessment.commits == 0
