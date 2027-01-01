"""Nested scrolling must expose a new viewport, never click a container or hidden marker."""

import pytest

from webpilot.agent.context import make_context
from webpilot.agent.memory import TraceMemory
from webpilot.browser.session import open_session
from webpilot.config import Settings
from webpilot.eval.miniwob import translate
from webpilot.lab.world import make_world
from webpilot.models import Action, Mode, RunRequest

pytestmark = pytest.mark.browser

CSS = """<style>main{display:flex;gap:20px}
section{overflow-y:auto;width:360px;height:150px;border:1px solid}
p{height:45px;margin:0;padding-left:10px}</style>"""


def panel(name, count=10):
    return (
        f'<section aria-label="{name}">'
        + "".join(f"<p><button>{name}条目 {i}</button></p>" for i in range(count))
        + "</section>"
    )


@pytest.mark.parametrize("mode", [Mode.AUTO, Mode.DOM, Mode.FUSION, Mode.VISION])
async def test_reveal_inside_one_scroll_region(browser, mode):
    req = RunRequest(goal="查找东馆条目 6", mode=mode, record=False)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        await session.page.set_content(CSS + panel("东馆"))
        top = await session.observe(req.goal)
        (area,) = [e for e in top.elements if e.scroll]
        assert area.scroll.top == 0 and area.scroll.limit == 300
        target = next(e for e in top.elements if e.name == "东馆条目 6")
        # Coordinates are on screen but hidden by the parent's clipping boundary.
        assert target.box.on_screen(top.width, top.height) and not target.visible
        ctx = make_context(req.goal, top, TraceMemory(), 2400, 10)
        if mode == Mode.VISION:
            assert "东馆" not in ctx and "↕" in ctx
            assert (
                await session.execute(Action(tool="click", target=target.id), top)
            ).code == "stale"
        else:
            assert f"[{area.id}] scroll 东馆" in ctx
        assert (await session.execute(Action(tool="click", target=area.id), top)).code == "stale"
        result = await session.execute(Action(tool="scroll", value="down"), top)
        assert result.ok and result.changed
        middle = await session.observe(req.goal)
        (second,) = [e for e in middle.elements if e.scroll]
        assert second.scroll.top > 0 and middle.scroll_y == top.scroll_y == 0
        assert middle.fingerprint != top.fingerprint
        result = await session.execute(
            Action(tool="scroll", target=second.id, value="down"), middle
        )
        assert result.ok and result.changed
        lower = await session.observe(req.goal)
        assert next(e.visible for e in lower.elements if e.name == "东馆条目 6")
        assert not next(e.visible for e in lower.elements if e.name == "东馆条目 0")
        await session.page.evaluate(
            """() => document.addEventListener("click",e=>document.title=e.target.innerText)"""
        )
        entry = next(e.id for e in lower.elements if e.name == "东馆条目 6")
        result = await session.execute(Action(tool="click", target=entry), lower)
        assert result.ok and await session.page.title() == "东馆条目 6"


async def test_multiple_containers_need_an_explicit_target(browser):
    req = RunRequest(goal="查看西馆列表", record=False)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        page = session.page
        await page.set_content(CSS + "<main>" + panel("东馆") + panel("西馆") + "</main>")
        top = await session.observe(req.goal)
        assert [e.name for e in top.elements if e.scroll] == ["东馆", "西馆"]
        rejected = await session.execute(Action(tool="scroll", value="down"), top)
        assert rejected.code == "precondition" and "多个" in rejected.detail
        normal = next(e for e in top.elements if not e.scroll)
        assert (
            await session.execute(Action(tool="scroll", value="down", target=normal.id), top)
        ).code == "stale"
        target = next(e.id for e in top.elements if e.name == "西馆")
        scroll = Action(tool="scroll", value="down", target=target)
        assert (await session.execute(scroll, top)).ok
        offsets = await page.locator("section").evaluate_all("es=>es.map(e=>e.scrollTop)")
        assert offsets[0] == 0 and offsets[1] > 0
        with pytest.raises(ValueError, match="BrowserGym"):
            translate(scroll, top)
        # A new pair with the original accessible name makes relocation ambiguous.
        await page.locator("section").last.evaluate("e=>e.outerHTML=e.outerHTML+e.outerHTML")
        assert (await session.execute(scroll, top)).code == "stale"


async def test_scroll_extent_participates_in_fingerprint_without_changing_page_text(browser):
    req = RunRequest(goal="滚动列表", record=False)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        await session.page.set_content(
            CSS + "<section><div style='height:800px'>区块</div></section>"
        )
        obs = await session.observe(req.goal)
        result = await session.execute(Action(tool="scroll", value="down"), obs)
        newer = await session.observe(req.goal)
        assert obs.text == newer.text and obs.scroll_y == newer.scroll_y
        assert result.changed and obs.fingerprint != newer.fingerprint
        assert (await session.execute(Action(tool="scroll", value="up"), newer)).ok
        restored = await session.observe(req.goal)
        assert restored.fingerprint == obs.fingerprint
        blocked = await session.execute(Action(tool="scroll", value="up"), restored)
        assert blocked.code == "precondition"


async def test_nested_scroller_on_large_page_is_not_evicted_by_native_buttons(browser):
    req = RunRequest(goal="查找东馆条目 359", record=False)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        await session.page.set_content(CSS + panel("东馆", 360))
        top = await session.observe(req.goal)
        assert len(top.elements) <= 180 and top.truncated
        (area,) = [e for e in top.elements if e.scroll]
        assert area.name == "东馆" and area.visible
        await session.page.locator("section").evaluate("e=>e.scrollTop=e.scrollHeight")
        end = await session.observe(req.goal)
        assert next(e.visible for e in end.elements if e.name == "东馆条目 359")
        assert not next(e.scroll for e in end.elements if e.scroll).can_move("down")
        assert "东馆条目 359" in make_context(req.goal, end, TraceMemory(), 1400, 8)
