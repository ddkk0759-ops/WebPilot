"""Ensure the transfer cases are solvable before asking a planner to try."""

import importlib
from pathlib import Path

import pytest

from webpilot.models import Action, Decision

pytestmark = pytest.mark.browser
SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


async def test_transfer_pages_are_independent_of_goal_and_each_question_is_verifiable(
    browser, monkeypatch
):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    site = importlib.import_module("hours_transfer")
    cases = site.schedule()
    assert len(cases) == len({q.key for q in cases}) == 32
    pages = {}
    for q in cases:
        goal = q.request().goal
        async with site.environment(browser, q) as env:
            initial = await env.observe(goal)
            observation = initial
            html = env.site.page("/hours")
            assert pages.setdefault((q.layout, q.edition), html) == html
            assert q.name in initial.text and not initial.truncated
            assert not (await env.verify(observation, "不是" + q.expected)).passed
            if q.available:
                assert q.expected not in initial.text
                assert not (await env.verify(initial, q.expected)).passed
                target = next(e.id for e in initial.elements if e.href == q.destination)
                click = Decision(action=Action(tool="click", target=target), intent="进入已知目标")
                result = await env.act(click, initial)
                assert result.ok and result.changed
                observation = await env.observe(goal)
                assert q.destination == observation.url
                assert q.expected in observation.text
                assert not (await env.verify(observation, "不是" + q.expected)).passed
                assert not q.accepted(q.expected + " 或 13:00")
                if q.layout == "pair":
                    assert not q.accepted(q.clock(q.index, 1 - q.field))
                    assert not q.accepted(q.board.fields[1 - q.field] + q.expected)
            check = await env.verify(observation, q.expected)
            assert check.passed and check.independent, q.key
    assert len(set(pages.values())) == 8
