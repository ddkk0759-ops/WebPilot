"""Check the browser facts separately from the local model and its prompts."""

import importlib
from pathlib import Path

import pytest

from webpilot.models import Action, Decision

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def test_order_and_layout_do_not_change_the_question_or_the_answer(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    site = importlib.import_module("timetable_site")
    cases = site.schedule()
    assert len(cases) == len({q.key for q in cases}) == 24
    repeated = {}
    lists = {}
    for q in cases:
        values = q.board.slots[q.index]
        assert len(set(values)) == 4
        assert q.day in q.request().goal and q.name in q.request().goal
        prompt = (q.request(), q.evidence())
        assert repeated.setdefault((q.topic, q.index), prompt) == prompt
        page = site.TimetableSite(q.board, q.layout)
        html = page.page("/hours")
        assert lists.setdefault(q.topic, html) == html
        assert all(t not in html for row in q.board.slots for t in row)
        assert all(page.page("/site/" + str(q.index)).count(t) == 1 for t in values)
    assert len(repeated) == 8
    assert len(lists) == 2


@pytest.mark.browser
async def test_all_cells_are_verifiable_but_neighbours_and_old_views_fail(browser, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    site = importlib.import_module("timetable_site")
    for q in site.schedule():
        async with site.environment(browser, q) as env:
            initial = await env.observe(q.request().goal)
            assert not (await env.verify(initial, q.expected)).passed
            target = next(e.id for e in initial.elements if e.href == q.destination)
            click = Decision(action=Action(tool="click", target=target), intent="查看这条记录")
            assert (await env.act(click, initial)).ok
            obs = await env.observe(q.request().goal)
            assert not obs.truncated and obs.url == q.destination
            for value in q.board.slots[q.index]:
                assert value in obs.text
                assert (await env.verify(obs, value)).passed == (value == q.expected)
            assert not (await env.verify(obs, "不是" + q.expected)).passed
            assert not (await env.verify(obs, q.expected + " 或 18:00")).passed
            assert (await env.verify(obs, q.expected)).evidence == q.evidence()
            if q.index == 0:
                page = env.session.page
                marker = page.get_by_text(q.expected, exact=True)
                await marker.evaluate("(e)=>e.textContent='12:34'")
                assert await site.visible_cell(page, q) != q.expected
                assert not (await env.verify(obs, q.expected)).passed
