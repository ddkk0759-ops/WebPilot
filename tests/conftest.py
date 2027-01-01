import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from playwright.async_api import Browser, async_playwright

from webpilot.browser.session import chromium
from webpilot.config import Settings


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--fresh-browser",
        action="store_true",
        help="每条用例启动新的 Chromium 进程，便于排查浏览器级别的差异",
    )


def _browser_scope(*, fixture_name: str, config: pytest.Config) -> str:
    return "function" if config.getoption("--fresh-browser") else "module"


@pytest_asyncio.fixture(scope=_browser_scope)
async def _agent_browser() -> AsyncIterator[Browser]:
    async with chromium(Settings()) as instance:
        yield instance


@pytest_asyncio.fixture
async def browser(_agent_browser: Browser) -> AsyncIterator[Browser]:
    """Share the process only. Never pass a page or its storage to a later test."""
    assert not _agent_browser.contexts
    try:
        yield _agent_browser
    finally:
        for context in _agent_browser.contexts:
            await context.close()


@pytest_asyncio.fixture(scope=_browser_scope)
async def ui_browser() -> AsyncIterator[Browser]:
    # This browser plays the operator. The agent's restricted Chromium is always separate.
    async with async_playwright() as driver:
        instance = await driver.chromium.launch(headless=True)
        try:
            yield instance
        finally:
            await instance.close()


def pytest_collection_modifyitems(items: list) -> None:
    """A model may send data off-device and incur costs. It requires explicit opt-in."""
    if os.environ.get("WEBPILOT_TEST_MODEL") != "1":
        for item in items:
            if "model" in item.keywords:
                item.add_marker(
                    pytest.mark.skip(
                        reason="set WEBPILOT_TEST_MODEL=1 to call the configured model"
                    )
                )
