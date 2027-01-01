"""Queue visibility with deterministic workers, no external model or browser."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import Mock

from webpilot import service
from webpilot.config import Settings
from webpilot.models import RunRequest, Status
from webpilot.service import Approval, Manager, Preview


async def test_waiting_user_is_updated_when_another_task_needs_attention(tmp_path, monkeypatch):
    manager = Manager(Settings(data_dir=tmp_path, concurrency=1, queue_size=4))
    opening = asyncio.Event()
    ready = asyncio.Event()
    active = asyncio.Queue()
    decide = asyncio.Event()
    forever = asyncio.Event()

    async def slow_start():
        opening.set()
        await ready.wait()
        return object()

    async def fake_run(request, *, events, **_):
        active.put_nowait(events.uid)
        if request.confirm_writes:
            await decide.wait()
            events.pending = Preview(
                index=1,
                title="private",
                url="private",
                frame=None,
                width=10,
                height=10,
                channels=["dom"],
                rationale="private",
            )
            await events.confirm_write("bag_add", "private approval")
        await forever.wait()

    monkeypatch.setattr(manager, "_get_browser", slow_start)
    monkeypatch.setattr(service, "run", fake_run)
    first = manager.submit(RunRequest(scenario="lantern", policy="model", confirm_writes=True)).id
    try:
        async with asyncio.timeout(10):
            await opening.wait()
            assert manager.live(first).waiting.reason == "browser"
            second = manager.submit(RunRequest(scenario="booking", policy="model")).id
            local = manager.submit(RunRequest(scenario="compare")).id
            assert manager.live(second).waiting.reason == "model"
            assert manager.live(local).waiting.reason == "capacity"
            ready.set()
            assert await active.get() == first
            assert manager.live(first).waiting is None
            queued = manager.live(second)
            revision = queued.run.revision
            async with manager.watch(second) as changed:
                await manager.control(first, "pause")
                await changed.wait()
                assert manager.live(second).waiting.paused == 1
                assert manager.live(local).waiting.awaiting_approval == 0
                changed.clear()
                await manager.control(first, "resume")
                await changed.wait()
                assert manager.live(second).waiting.paused == 0
                changed.clear()
                manager.notify(first)
                assert not changed.is_set()
                decide.set()
                await changed.wait()
                live = manager.live(second)
                assert live.run.revision == revision and live.run.status == Status.QUEUED
                assert live.sequence > queued.sequence
                assert (
                    live.waiting.awaiting_approval
                    == manager.live(local).waiting.awaiting_approval
                    == 1
                )
                ticket = manager.live(first).pending.write.ticket
                assert all(s not in live.model_dump_json() for s in [ticket, "private", first])
                changed.clear()
                manager.approve(first, Approval(index=1, ticket=ticket))
                await changed.wait()
                assert manager.live(second).sequence > live.sequence
                assert manager.live(second).waiting.awaiting_approval == 0
                assert manager.live(local).waiting.paused == 0
                await manager.control(first, "cancel")
                assert await active.get() == local
                while manager.live(second).waiting.reason == "model":
                    changed.clear()
                    await changed.wait()
                assert manager.live(second).waiting.reason == "capacity"
                await manager.control(local, "cancel")
                assert await active.get() == second
                assert manager.live(second).waiting is None
            await manager.control(second, "cancel")
            for uid in (first, second, local):
                live = manager.live(uid)
                assert live.run.status == Status.CANCELLED
                assert "waiting" not in live.model_dump()
            assert not manager._listeners and not manager.jobs
    finally:
        await manager.close()


async def test_disconnected_driver_is_retired_before_new_jobs_share_a_replacement(
    tmp_path, monkeypatch
):
    manager = Manager(Settings(data_dir=tmp_path))
    events = []

    @asynccontextmanager
    async def driver(settings):
        connection = Mock()
        connection.is_connected.return_value = True
        events.append(("start", connection))
        try:
            yield connection
        finally:
            events.append(("stop", connection))
            if not connection.is_connected():
                raise service.Error("browser already gone")

    monkeypatch.setattr(service, "chromium", driver)
    try:
        first = await manager._get_browser()
        first.is_connected.return_value = False
        second, shared = await asyncio.gather(manager._get_browser(), manager._get_browser())
        assert second is shared and first is not second
        assert events == [("start", first), ("stop", first), ("start", second)]
    finally:
        await manager.close()
    assert events[-1] == ("stop", second) and len(events) == 4
