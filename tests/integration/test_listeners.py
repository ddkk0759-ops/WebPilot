"""A painted pointer is not a click target. Native controls keep priority."""

from __future__ import annotations

import pytest
from playwright.async_api import Page
from playwright.sync_api import sync_playwright

from webpilot.agent.context import make_context
from webpilot.agent.memory import TraceMemory
from webpilot.browser.listeners import MAX_PROBES, click_refs
from webpilot.browser.perception import MAX_ELEMENTS, read_page
from webpilot.browser.session import open_session
from webpilot.config import Settings
from webpilot.eval.gym_worker import read_dom
from webpilot.lab.world import make_world
from webpilot.models import Action, Mode, RunRequest

pytestmark = pytest.mark.browser

MARKUP = """
<title>未触发</title>
<style>span {cursor:pointer}</style>
<button>返回</button><span bid="1">未绑定</span>
<span bid="2" id="real">查看馆藏</span>
<span bid="3" id="property">用户中心</span>
<label><input type="checkbox"><span bid="4">选框标签</span></label>
<span bid="5" aria-disabled="true" id="disabled">不可用</span>
<div style="opacity:0"><span id="transparent" bid="6">不可见</span></div>
<script>
window.events = 0;
window.act = () => { document.title="已触发"; window.events+=1 };
document.querySelector('#real').addEventListener('click',act);
document.querySelector('#property').onclick = act;
document.querySelector('#transparent').addEventListener('click',act);
document.querySelector('#disabled').addEventListener('click',act);
</script>
"""


async def prepared(page: Page) -> None:
    # The lab disallows inline page scripts. Install fixture listeners explicitly.
    markup, script = MARKUP.split("<script>")
    await page.set_content(markup)
    await page.evaluate("() => {" + script.split("</script>")[0] + "}")


@pytest.mark.parametrize("mode", [Mode.AUTO, Mode.FUSION, Mode.VISION])
async def test_only_confirmed_listeners_get_actionable_numbers(browser, mode):
    req = RunRequest(goal="点击查看馆藏", mode=mode, record=False)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        await prepared(session.page)
        obs = await session.observe(req.goal)
        assert {e.name for e in obs.elements if e.listener} == {"查看馆藏", "用户中心"}
        assert not any(e.name == "未绑定" for e in obs.elements)
        assert await session.page.title() == "未触发"
        (target,) = [e for e in obs.elements if e.name == "查看馆藏"]
        assert target.visible and target.ref.startswith("dom:")
        if mode != Mode.VISION:
            ctx = make_context(req.goal, obs, TraceMemory(), 3000, 10)
            assert f"[{target.id}] button 查看馆藏" in ctx
        assert (await session.execute(Action(tool="click", target=target.id), obs)).ok
        assert await session.page.evaluate("window.events") == 1


async def test_removed_listener_cannot_be_reused_after_observation(browser):
    req = RunRequest(goal="点击查看馆藏", record=False)
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        await prepared(session.page)
        obs = await session.observe(req.goal)
        (target,) = [e for e in obs.elements if e.name == "查看馆藏"]
        await session.page.locator("#real").evaluate("e=>e.removeEventListener('click',act)")
        result = await session.execute(Action(tool="click", target=target.id), obs)
        assert result.code == "stale" and not result.ok
        assert await session.page.title() == "未触发"


async def test_modal_occlusion_and_duplicate_dom_refs_do_not_authorize_a_click(browser):
    page = await browser.new_page()
    try:
        await page.set_content(MARKUP)
        await page.evaluate("""() => {
            document.querySelector('#property').setAttribute('data-webpilot-id','77');
            document.querySelector('#real').setAttribute('data-webpilot-id','77');
            const overlay=document.createElement('div');
            overlay.style='position:fixed;inset:0;background:#fff;z-index:20';
            document.body.append(overlay);
        }""")
        assert await click_refs(page, ["77", "not a reference", '"']) == set()
        obs, _ = await read_page(page, Mode.AUTO, [])
        assert not any(e.listener for e in obs.elements)
        await page.evaluate("""() => {
            const modal=document.createElement('dialog');
            modal.innerHTML='<button>关掉它</button>';
            document.body.append(modal);modal.showModal();
        }""")
        obs, _ = await read_page(page, Mode.AUTO, [])
        assert [e.name for e in obs.elements] == ["关掉它"]
    finally:
        await page.close()


async def test_probe_budget_and_native_overflow_keep_real_controls_reachable(browser):
    page = await browser.new_page()
    try:
        await page.set_content(
            "<style>span {cursor:pointer}</style>"
            + "".join(f"<span>{i}文</span> " for i in range(MAX_PROBES + 8))
            + "".join(f"<p><button>常规 {i}</button></p>" for i in range(MAX_ELEMENTS + 50))
        )
        await page.evaluate("""() => document.querySelectorAll('span').forEach(e=>
            e.addEventListener('click',()=>document.title=e.textContent))""")
        obs, _ = await read_page(page, Mode.AUTO, [])
        assert len(obs.elements) == MAX_ELEMENTS and obs.truncated
        assert [e.id for e in obs.elements] == list(range(1, MAX_ELEMENTS + 1))
        assert sum(e.listener for e in obs.elements) == MAX_PROBES
        assert any(e.name == "常规 0" for e in obs.elements)
        assert not await page.title()
    finally:
        await page.close()


@pytest.mark.parametrize("mode", [Mode.DOM, Mode.AX])
async def test_single_channel_controls_do_not_gain_debugger_probes(browser, mode):
    page = await browser.new_page()
    try:
        await page.set_content(MARKUP)
        obs, _ = await read_page(page, mode, [])
        assert not any(e.listener for e in obs.elements)
        assert not any(e.name == "查看馆藏" for e in obs.elements)
    finally:
        await page.close()


def test_gym_filters_css_decoys_without_ever_activating_them():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content(MARKUP)
            dom = read_dom(page)
            assert {e["name"] for e in dom["nodes"] if not e["disabled"]} == {
                "查看馆藏",
                "用户中心",
            }
            assert page.evaluate("window.events") == 0
        finally:
            browser.close()


@pytest.mark.parametrize("layout", ["focusable", "plain", "late", "partially_visible"])
async def test_named_candidates_inside_regions_or_after_decoys_still_need_direct_clicks(
    browser, layout
):
    req = RunRequest(goal="点击查看馆藏", record=False)
    node = '<span id="real" style="display:inline-block;cursor:pointer;padding:9px">查看馆藏</span>'
    markup = {
        "focusable": '<div tabindex="0" style="overflow:auto;height:110px">'
        + node
        + '<div style="height:210px">更多</div></div>',
        "plain": '<span id="real">查看馆藏</span><span id="other">未提及标签</span>',
        "late": '<span style="cursor:pointer">占位</span> ' * (MAX_PROBES + 14) + node,
        "partially_visible": '<div style="overflow:auto;height:80px"><div style="height:60px">更多</div>'
        + node.replace("9px", "28px")
        + "</div>",
    }[layout]
    async with open_session(browser, Settings(), req, make_world(42)) as session:
        await session.page.set_content(markup)
        await session.page.evaluate("""() => {
            window.events = 0;
            for (const n of document.querySelectorAll("span[id]"))
              n.addEventListener("click", () => window.events++);
        }""")
        obs = await session.observe(req.goal)
        (real,) = [e for e in obs.elements if e.listener]
        assert real.visible and real.name == "查看馆藏"
        if layout == "plain":
            assert await session.page.locator("#other").get_attribute("data-webpilot-id") is None
        assert await session.page.evaluate("window.events") == 0
        assert (await session.execute(Action(tool="click", target=real.id), obs)).ok
        assert await session.page.evaluate("window.events") == 1


async def test_named_decoy_and_visual_mode_do_not_gain_text_based_targets(browser):
    page = await browser.new_page()
    try:
        await page.set_content("<span id=inert>查看馆藏</span> <span id=real>查看馆藏</span>")
        await page.locator("#real").evaluate(
            "e => e.addEventListener('click',()=>document.title='clicked')"
        )
        for mode in (Mode.VISION, Mode.DOM, Mode.AX):
            obs, _ = await read_page(page, mode, [], goal="点击查看馆藏")
            assert not any(e.listener for e in obs.elements)
        for mode in (Mode.AUTO, Mode.FUSION):
            obs, _ = await read_page(page, mode, [], goal="点击查看馆藏")
            (target,) = [e for e in obs.elements if e.listener]
            assert target.ref == "dom:" + await page.locator("#real").get_attribute(
                "data-webpilot-id"
            )
            assert not await page.title()
    finally:
        await page.close()
