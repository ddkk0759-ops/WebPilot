"""Real Chromium actions on a local page that can become ready again."""

import importlib
import os
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from webpilot.agent.transcription import transcription
from webpilot.models import Action, Tool

pytestmark = pytest.mark.gym


def test_real_worker_reloads_bindings_and_never_writes_on_a_lost_pairing(monkeypatch):
    try:
        import browsergym.core
    except ModuleNotFoundError:
        if os.environ.get("WEBPILOT_REQUIRE_GYM") == "1":
            raise
        pytest.skip("BrowserGym not installed")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    fixture = importlib.import_module("form_changes")
    with sync_playwright() as driver:
        monkeypatch.setattr(browsergym.core, "_PLAYWRIGHT", driver)
        with fixture.environment(fixture.TABLE) as env:
            task = fixture.prepare(env, "click")
            page = task.page
            old, _ = task.observe()
            assert transcription(task.goal, old).pending() is None
            click = fixture.PROPOSALS["click"].model_dump(mode="json")
            page.evaluate("change('loading')")
            assert task.act(click)["code"] == "not_sent"
            waiting, _ = task.observe()
            assert waiting.form_lost and "vision" not in waiting.channels
            assert task.act(click)["code"] == "not_sent"
            assert not page.evaluate("window.events")
            task.observe()
            page.evaluate("""() => {
                document.querySelector('form').removeAttribute('aria-busy');
                change('source');
            }""")
            assert task.act(Action(tool=Tool.WAIT).model_dump(mode="json"))["ok"]
            restored, _ = task.observe()
            assert not restored.form_lost
            mismatch = transcription(task.goal, restored).pending()
            assert mismatch.value == "P9" and mismatch.field.value == "P8"
            fill = Action(tool=Tool.FILL, target=mismatch.field.id, value=mismatch.value)
            assert task.act(fill.model_dump(mode="json"))["ok"]
            ready, _ = task.observe()
            assert transcription(task.goal, ready).pending() is None
            assert task.act(click)["ok"]
            assert page.evaluate("window.events") == [["input", "R5", "P9"], ["submit", "R5", "P9"]]

            for route, change in [
                ("enter", "hidden"),
                ("spacebar", "duplicate"),
                ("fill", "label"),
            ]:
                test = fixture.prepare(env, route)
                test.observe()
                test.page.evaluate("name=>change(name)", change)
                before = fixture.PROPOSALS[route].model_dump(mode="json")
                assert test.act(before)["code"] == "not_sent"
                lost, _ = test.observe()
                assert lost.form_lost
                assert test.act(before)["code"] == "not_sent"
                assert not test.page.evaluate("window.events")
