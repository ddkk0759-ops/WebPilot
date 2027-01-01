"""Exercise physical row boundaries independently of text and AX reading order."""

import importlib
from pathlib import Path

import pytest

from webpilot.agent.context import make_context
from webpilot.agent.memory import TraceMemory
from webpilot.agent.recovery import FIELD_EXAMPLE, needs_field_image, visible_field
from webpilot.browser.perception import read_page
from webpilot.browser.session import open_session
from webpilot.config import Settings
from webpilot.lab.world import make_world
from webpilot.models import Mode, Observation, RunRequest

pytestmark = pytest.mark.browser
SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
GOAL = "查询枫林中心的咨询柜台，只回答字段值。"
STYLE = """<style>
body {font:18px sans-serif;padding:30px}main {width:550px}
li,dl>div,.cols {display:flex;justify-content:space-between;height:42px;gap:10px}
b {font-weight:normal} table {width:100%} th{text-align:left} td{text-align:right}
</style>"""
LIST = """<ul>
<li><span>咨询柜台</span><b>一楼东侧接待区</b></li>
<li><span>退还柜台</span><b>二楼西侧服务区</b></li>
<li><span>自助机</span><b>三楼南侧大厅</b></li>
</ul>"""
COLUMNS = """<div class=cols><div>
<div>咨询柜台</div><div>退还柜台</div><div>自助机</div>
</div><div><div>一楼东侧接待区</div><div>二楼西侧服务区</div><div>三楼南侧大厅</div>
</div></div>"""


def markup(content):
    return STYLE + "<main><h1>枫林中心</h1>" + content + '<a href="/index">返回列表</a></main>'


async def observe(page, content):
    await page.set_content(markup(content))
    obs, _ = await read_page(page, Mode.AUTO, [], goal=GOAL)
    obs.channels = ["dom", "ax"]
    return obs


async def test_card_pages_require_exact_and_visible_title_label_and_original_value(
    browser, monkeypatch
):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    site = importlib.import_module("lookup_site")
    seen = {}
    for q in site.schedule():
        req = q.request()
        async with site.environment(browser, q) as env:
            obs = await env.observe(req.goal)
            assert obs.aligned_fields == 3 and obs.channels == ["dom", "ax"]
            assert obs.image is None
            assert seen.setdefault(q.index, obs.fingerprint) == obs.fingerprint
            item = visible_field(req.goal, obs)
            assert item and item.label == q.label and item.value == q.expected
            assert item.reminder() in make_context(
                req.goal, obs, TraceMemory(goal=req.goal), 2000, 4
            )
            assert (await env.verify(obs, q.expected)).passed
            neighbour = q.card.items[(q.field + 1) % 3][1]
            assert not (await env.verify(obs, neighbour)).passed
            assert not (await env.verify(obs, q.label + q.expected)).passed
            await env.session.page.locator("h1").evaluate("node=>node.textContent='不同的条目'")
            assert not (await env.verify(obs, q.expected)).passed
    assert len(seen) == 12


async def test_equal_text_cannot_substitute_for_row_alignment(browser):
    page = await browser.new_page(offline=True)
    try:
        upright = await observe(page, LIST)
        assert upright.aligned_fields == 3
        assert visible_field(GOAL, upright).value == "一楼东侧接待区"
        for shift in (
            "li:first-child b{transform:translateY(42px)}li:nth-child(2) b{transform:translateY(-42px)}",
            "li:first-child b{transform:translateX(1300px)}",
            "li:first-child b{transform:translateX(-445px)}",
            "li:first-child b{opacity:0}",
            "li:first-child b{color:transparent}",
            "li:first-child b{color:rgba(255,0,0,0)}",
            "li:first-child b{overflow:hidden;width:1px}",
            "li:first-child b{-webkit-text-security:disc}",
            "li:first-child{flex-direction:row-reverse}",
            "li:first-child{transform:translateY(22px)}",
        ):
            bad = await observe(page, LIST + "<style>" + shift + "</style>")
            assert not bad.aligned_fields and not visible_field(GOAL, bad), shift
        swapped = await observe(
            page,
            LIST
            + """<style>
            li:first-child b{transform:translateY(42px)}
            li:nth-child(2) b{transform:translateY(-42px)}
            </style>""",
        )
        assert (swapped.text, swapped.ax) == (upright.text, upright.ax)
        assert swapped.fingerprint != upright.fingerprint
        assert needs_field_image(GOAL, swapped)
        await page.set_content(markup(LIST))
        await page.locator("b").first.evaluate("""node=>{
            const cover=document.createElement("div"), r=node.getBoundingClientRect();
            Object.assign(cover.style,{position:"fixed",zIndex:"3",background:"white",
              left:r.left+"px",top:r.top+"px",width:r.width+"px",height:r.height+"px"});
            document.body.append(cover);
        }""")
        covered, _ = await read_page(page, Mode.AUTO, [], goal=GOAL)
        assert not covered.aligned_fields
    finally:
        await page.close()


@pytest.mark.parametrize("mode", [Mode.AUTO, Mode.DOM, Mode.AX, Mode.VISION, Mode.FUSION])
async def test_columns_only_request_a_screenshot_where_the_mode_permits(browser, mode):
    req = RunRequest(goal=GOAL, policy="model", mode=mode, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.set_content(markup(COLUMNS))
        obs = await session.observe(GOAL)
        assert not obs.aligned_fields
        assert not visible_field(GOAL, obs)
        assert bool(obs.image) == (mode in {Mode.AUTO, Mode.FUSION, Mode.VISION})
        if mode == Mode.AUTO:
            assert "是否同行" in obs.rationale
        prompt = make_context(GOAL, obs, TraceMemory(goal=GOAL), 2000, 3)
        assert ("请在截图上核实" in prompt) == (mode in {Mode.AUTO, Mode.FUSION})
        assert "按标题和字段核对" not in prompt and FIELD_EXAMPLE not in prompt


async def test_alignment_metadata_is_not_attached_without_a_supported_card(browser):
    page = await browser.new_page(offline=True)
    try:
        for body in (
            COLUMNS,
            "<h2>其他标题</h2>" + LIST,
            LIST.replace("<span>咨询柜台</span>", "<span>咨询柜台</span><span>备注</span>"),
            LIST.replace("咨询柜台", "<span>咨询柜台</span>"),
            LIST + "<p>此处还有额外条件</p>",
            LIST + LIST,
            LIST.replace("<ul>", "<ul>" + "<li><span>其他</span><b>更远</b></li>" * 7),
            LIST.replace("<ul>", "<ul><li>无值</li>"),
            "<table><tr><th rowspan=2>咨询柜台</th><td>一楼</td></tr><tr><td>二楼</td></tr></table>",
        ):
            obs = await observe(page, body)
            assert not obs.aligned_fields and "aligned_fields" not in obs.model_dump()
            assert not visible_field(GOAL, obs)
        obs = await observe(page, LIST)
        assert Observation.model_validate_json(obs.model_dump_json()).aligned_fields == 3
        assert not visible_field(GOAL, obs.model_copy(update={"aligned_fields": 2}))
    finally:
        await page.close()
