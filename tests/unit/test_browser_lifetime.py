"""Exercise cancellation at precise lifecycle boundaries without relying on machine speed."""

import asyncio

import pytest

from webpilot.browser import session
from webpilot.config import Settings
from webpilot.models import RunRequest


class Gate:
    def __init__(self):
        self.started = asyncio.Event()
        self.proceed = asyncio.Event()
        self.visits = 0

    async def wait(self):
        self.visits += 1
        self.started.set()
        await self.proceed.wait()


@pytest.mark.parametrize(
    "phase", ["driver", "browser", "context", "session", "close_context", "close_browser", "stop"]
)
async def test_cancellation_does_not_leak_a_driver_browser_or_profile(phase, monkeypatch):
    settings = Settings()
    gate = Gate()
    recorded = []

    async def checkpoint(name):
        recorded.append(name)
        if phase == name:
            await gate.wait()

    class FakeDriver:
        @property
        def chromium(self):
            return self

        async def start(self):
            await checkpoint("driver")
            return self

        async def launch(self, **options):
            await checkpoint("browser")
            return FakeBrowser()

        async def stop(self):
            await checkpoint("stop")

    class FakeBrowser:
        async def new_context(self, **options):
            await checkpoint("context")
            return FakeContext()

        async def close(self):
            await checkpoint("close_browser")

    class FakeContext:
        def set_default_timeout(self, t):
            pass

        def set_default_navigation_timeout(self, t):
            pass

        async def close(self):
            await checkpoint("close_context")

    class FakeNetwork:
        def __init__(self, *args, **kwargs):
            pass

        async def install(self, context, start):
            await checkpoint("session")

        async def close(self):
            await checkpoint("close_network")

    class FakeSession:
        def __init__(self, *args):
            pass

        async def start(self, start):
            await checkpoint("start_page")

    monkeypatch.setattr(session, "async_playwright", FakeDriver)
    monkeypatch.setattr(session, "Network", FakeNetwork)
    monkeypatch.setattr(session, "BrowserSession", FakeSession)

    async def execute():
        request = RunRequest(goal="仅测试资源生命周期")
        async with (
            session.chromium(settings) as browser,
            session.open_session(browser, settings, request, None),
        ):
            recorded.append("run")

    async with asyncio.timeout(3):
        task = asyncio.create_task(execute())
        await gate.started.wait()
        task.cancel("first")
        await asyncio.sleep(0)
        task.cancel("second")
        await asyncio.sleep(0)
        if phase != "session":
            assert not task.done()
        gate.proceed.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert gate.visits == 1
    assert recorded.count("stop") == 1
    assert recorded.count("close_browser") == int(phase != "driver")
    assert recorded.count("close_context") == int(phase not in ("driver", "browser"))
    assert recorded.count("close_network") == recorded.count("close_context")
    assert recorded[-1] == "stop"
    if phase in ("driver", "browser", "context", "session"):
        assert "start_page" not in recorded and "run" not in recorded
    else:
        assert recorded[-5:] == ["run", "close_context", "close_network", "close_browser", "stop"]


@pytest.mark.parametrize("cancel", [True, False])
async def test_failed_startup_never_releases_a_missing_handle(cancel):
    gate = Gate()
    closed = []

    async def fail():
        await gate.wait()
        raise RuntimeError("driver not available")

    async def close(resource):
        closed.append(resource)

    async def start():
        async with session._owned(fail(), close):
            pytest.fail("a failed acquisition must not enter the body")

    async with asyncio.timeout(3):
        task = asyncio.create_task(start())
        await gate.started.wait()
        if cancel:
            task.cancel()
            await asyncio.sleep(0)
        gate.proceed.set()
        with pytest.raises(asyncio.CancelledError if cancel else RuntimeError):
            await task
    assert closed == []
