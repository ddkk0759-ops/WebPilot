"""Preserve evidence even if the entire task ends during a browser action."""

import asyncio
import sqlite3
from types import SimpleNamespace

import pytest
from playwright.async_api import Locator

from webpilot import runtime
from webpilot.config import Settings
from webpilot.lab.intent import prepare_request
from webpilot.models import RunRequest, Status
from webpilot.service import Busy, Manager
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import zip_trace
from webpilot.web.trace import read_trace

pytestmark = pytest.mark.browser


@pytest.mark.parametrize("cut", ["deadline", "cancel", "before"])
async def test_task_level_interruption_leaves_an_honest_last_step(
    browser, tmp_path, monkeypatch, cut
):
    settings = Settings()
    req = prepare_request(RunRequest(scenario="lantern", record=False))
    journal = Journal(tmp_path / "record")
    view = journal.create(req, model=settings.model)
    journal.transition(view.id, Status.RUNNING)
    original = Locator.click
    clicks = 0
    reached = asyncio.Event()
    deadline = asyncio.timeout(40)
    # Use the runtime's real timeout scope but move its deadline as soon as
    # dispatch is proven. This avoids sleep-based races on differently paced CPUs.
    monkeypatch.setattr(runtime, "asyncio", SimpleNamespace(timeout=lambda _: deadline))

    async def cut_action(locator, **options):
        nonlocal clicks
        if await locator.get_attribute("id") != "add":
            return await original(locator, **options)
        if cut != "before":
            await original(locator, **options)
            if options.get("trial"):
                return
            clicks += 1
            assert await locator.page.evaluate("JSON.parse(localStorage.bag)[0].qty") == 1
        reached.set()
        if cut == "deadline":
            deadline.reschedule(asyncio.get_running_loop().time())
        await asyncio.Future()

    monkeypatch.setattr(Locator, "click", cut_action)
    task = asyncio.create_task(
        runtime.run(
            req,
            browser=browser,
            settings=settings,
            events=Recorder(journal, view.id),
            run_id=view.id,
        )
    )
    try:
        await asyncio.wait_for(reached.wait(), timeout=20)
        if cut == "deadline":
            result = await asyncio.wait_for(task, timeout=10)
            assert result.status == Status.TIMEOUT and result.error_code == "timeout"
            assert "执行页面操作时超时" in result.reason and "可能已生效" in result.reason
            saved = journal.finish(result)
        else:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            saved = journal.abort(view.id)
            assert saved.status == Status.CANCELLED
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    steps = journal.steps(view.id)
    path = tmp_path / "cut.zip"
    path.write_bytes(zip_trace(saved, steps))
    current, restored = read_trace(path)
    assert current.status == saved.status
    if cut == "before":
        assert clicks == 0 and "可能已生效" not in current.result.reason
        assert current.result.write_review is None
        assert all(not step.outcome.effect for step in restored)
    else:
        assert clicks == 1 and "可能已生效" in current.result.reason
        end = restored[-1]
        assert not end.replan and end.outcome.code == "write_unknown"
        assert end.outcome.effect.status == "unknown"
        assert end.outcome.effect.interruption == "task_ended"
        review = current.result.write_review
        assert review.recorded and review.index == end.index and review.operation == "bag_add"
        assert [r.id for r in journal.recent(needs_review=True)] == [view.id]
        review.operation = "reserve"
        path.write_bytes(zip_trace(current, restored))
        with pytest.raises(ValueError, match="未确认写入提示"):
            read_trace(path)
        review.operation = "bag_add"
        current.status = current.result.status = Status.SUCCEEDED
        path.write_bytes(zip_trace(current, restored))
        with pytest.raises(ValueError, match="未确认写入"):
            read_trace(path)


@pytest.mark.parametrize("stop", ["shutdown", "cancel"])
async def test_service_keeps_dispatched_step_before_closing_the_journal(
    browser, tmp_path, monkeypatch, stop
):
    """Model a service stop after the site changed but before the click returned."""
    manager = Manager(Settings(data_dir=tmp_path, concurrency=1))
    monkeypatch.setattr(manager, "_browser", browser)
    reached = asyncio.Event()
    clicks = []
    original = Locator.click

    async def hang_on_submit(locator, **options):
        if await locator.get_attribute("id") != "add":
            return await original(locator, **options)
        with manager.journal.connect() as db:
            marker = db.execute("SELECT * FROM pending_writes").fetchone()
        if options.get("trial"):
            assert marker is None
            return await original(locator, **options)
        assert marker["operation"] == "bag_add" and marker["run_id"] == active.id
        assert marker["idx"] == manager.live(active.id).pending.index
        await original(locator, **options)
        clicks.append(await locator.page.evaluate("JSON.parse(localStorage.bag)[0].qty"))
        reached.set()
        await asyncio.Future()

    monkeypatch.setattr(Locator, "click", hang_on_submit)
    active = manager.submit(RunRequest(scenario="lantern"))
    try:
        await asyncio.wait_for(reached.wait(), timeout=20)
        assert manager.live(active.id).pending
        if stop == "cancel":
            await manager.control(active.id, "cancel")
        # A job cancelled before its coroutine ever starts still needs a final result.
        queued = manager.submit(RunRequest(scenario="tracking"))
    finally:
        await manager.close()

    assert clicks == [1]
    view, steps = manager.journal.archive(active.id)
    assert view.status == Status.CANCELLED
    assert "可能已生效" in view.result.reason
    if stop == "shutdown":
        assert "服务已停止" in view.result.reason
    assert view.metrics.steps == len(steps) == steps[-1].index
    assert steps[-1].outcome.code == "write_unknown"
    assert steps[-1].outcome.effect.status == "unknown"
    history = tmp_path / "interrupted.zip"
    history.write_bytes(zip_trace(view, steps))
    restored, replay = read_trace(history)
    assert restored.result.reason == view.result.reason
    assert replay[-1].outcome == steps[-1].outcome
    waiting = manager.journal.get(queued.id)
    assert waiting.status == Status.CANCELLED and waiting.metrics.steps == 0
    assert "可能已生效" not in waiting.result.reason
    with manager.journal.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM pending_writes").fetchone()[0] == 0
    with pytest.raises(Busy, match="服务正在停止"):
        manager.submit(RunRequest(scenario="tracking"))


async def test_failed_local_checkpoint_never_dispatches_the_real_click(
    browser, tmp_path, monkeypatch
):
    store = Journal(tmp_path)
    req = prepare_request(RunRequest(scenario="lantern", record=False))
    uid = store.create(req).id
    store.transition(uid, Status.RUNNING)
    sent = []
    seen = []
    original = Locator.click

    async def observe(locator, **options):
        if not options.get("trial") and await locator.get_attribute("id") == "add":
            sent.append(1)
        return await original(locator, **options)

    def refuse(run_id, operation):
        seen.append((run_id, operation))
        raise sqlite3.OperationalError("test-only db failure")

    monkeypatch.setattr(store, "begin_write", refuse)
    monkeypatch.setattr(Locator, "click", observe)
    result = await runtime.run(req, browser=browser, events=Recorder(store, uid), run_id=uid)
    assert result.status == Status.FAILED and result.error_code == "blocked"
    assert "未发送" in result.reason and "test-only" not in result.reason
    assert seen == [(uid, "bag_add")] and not sent
    saved = store.finish(result)
    assert "可能已生效" not in saved.result.reason
    assert store.steps(uid)[-1].outcome.code == "blocked"
