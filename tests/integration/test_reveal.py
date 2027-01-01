"""Target discovery can require a separate action before the click is possible."""

import pytest
from pydantic import ValidationError

from webpilot.agent.context import make_context, rank_controls
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import parse_move
from webpilot.browser.session import open_session
from webpilot.config import Settings
from webpilot.eval.miniwob import translate
from webpilot.lab.world import make_world
from webpilot.models import Action, Element, Mode, Observation, RunRequest

pytestmark = pytest.mark.browser

MENU = """<style>nav{width:220px;padding:8px}
nav ul{display:none} nav:hover ul{display:block}</style>
<nav><span aria-haspopup="menu">馆藏服务</span>
<ul><li><button>馆藏查询</button></li></ul></nav>"""


@pytest.mark.parametrize("mode", [Mode.AUTO, Mode.DOM, Mode.FUSION])
async def test_hover_exposes_menu_entry_without_a_click(browser, mode):
    req = RunRequest(goal="悬停馆藏服务，点击馆藏查询", mode=mode, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        page = session.page
        await page.set_content(MENU)
        await page.evaluate("""() => {
            window.activated=[];
            document.addEventListener('click',e=>window.activated.push(e.target.innerText));
        }""")
        first = await session.observe(req.goal)
        (trigger,) = [e for e in first.elements if e.name == "馆藏服务"]
        assert trigger.popup and trigger.role == "hover"
        assert not any(e.name == "馆藏查询" for e in first.elements)
        assert (
            await session.execute(Action(tool="click", target=trigger.id), first)
        ).code == "stale"
        assert "hover" in make_context(req.goal, first, TraceMemory(), 1100, 6)
        hover = Action(tool="hover", target=trigger.id)
        assert (
            parse_move(
                '{"tool":"hover","target":' + str(trigger.id) + ',"intent":"展开菜单"}'
            ).action
            == hover
        )
        revealed = await session.execute(hover, first)
        assert revealed.ok and revealed.changed
        menu = await session.observe(req.goal)
        assert await page.evaluate("window.activated") == []
        (target,) = [e for e in menu.elements if e.name == "馆藏查询"]
        assert target.visible
        assert (await session.execute(Action(tool="click", target=target.id), menu)).ok
        assert await page.evaluate("window.activated") == ["馆藏查询"]


async def test_repeated_label_uses_branch_and_edition_even_under_tight_budget(browser):
    req = RunRequest(goal="点击《远山》南岸分馆编号 AB-147 的查看馆藏", record=False)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        page = session.page
        await page.set_content(
            "".join(
                f"<article><h3>远山</h3><p>{'南岸' if i % 2 else '西区'}分馆 AB-{i}</p>"
                f'<button value="AB-{i}">查看馆藏</button></article>'
                for i in range(150)
            )
        )
        await page.evaluate(
            """() => document.addEventListener('click',e=>document.title=e.target.value)"""
        )
        obs = await session.observe(req.goal)
        (target,) = [e for e in obs.elements if "AB-147" in e.context]
        assert rank_controls(req.goal, obs.elements)[0] == target
        context = make_context(req.goal, obs, TraceMemory(), 1000, 12)
        assert len(context) <= 1000
        assert f"[{target.id}] button 查看馆藏" in context and "南岸分馆 AB-147" in context
        # Move the whole card, not just its coordinate. The semantic identity stays unique.
        await (
            page.locator("article")
            .nth(147)
            .evaluate("e=>document.body.prepend(e.cloneNode(true))||e.remove()")
        )
        outcome = await session.execute(Action(tool="click", target=target.id), obs)
        assert outcome.ok and outcome.relocated
        assert await page.title() == "AB-147"


def test_hover_has_no_script_or_coordinate_arguments():
    with pytest.raises(ValidationError):
        Action(tool="hover")
    with pytest.raises(ValidationError):
        Action(tool="hover", target=1, value="200,50")
    obs = Observation(
        title="test", url="miniwob://menu", elements=[Element(id=1, ref="u21", role="button")]
    )
    assert translate(Action(tool="hover", target=1), obs) == "hover('u21')"
