"""A visible label and an identical control on another row have different identities."""

import pytest

from webpilot.agent.context import make_context
from webpilot.agent.forms import submission_issue
from webpilot.agent.loop import AgentLoop
from webpilot.agent.memory import TraceMemory
from webpilot.browser.session import open_session
from webpilot.config import Settings
from webpilot.eval.report import TraceCollector
from webpilot.lab.world import make_world
from webpilot.models import Action, Decision, Mode, RunRequest, Usage
from webpilot.runtime import PlaywrightEnv

pytestmark = pytest.mark.browser

STYLE = """<style>
article {display:flex;gap:15px;padding:10px;align-items:center}
.entry {display:inline-block;cursor:pointer;padding:8px}
</style>"""
NORTH = """<article>
<h2>乐园</h2><p>北门 9:00 · 暂停开放</p><span class=entry>查看出发点</span>
</article>"""
SOUTH = """<article>
<h2>乐园</h2><p>南门 9:00 · 可到达</p><button>查看出发点</button>
</article>"""
GOAL = "查看北门的出发点。若北门暂停开放，只回答页面状态。"


@pytest.mark.parametrize("swapped", [True, False])
@pytest.mark.parametrize("mode", [Mode.AUTO, Mode.FUSION])
async def test_one_number_and_one_unnumbered_label_keep_their_rows(browser, mode, swapped):
    req = RunRequest(goal=GOAL, mode=mode, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as s:
        await s.page.set_content(STYLE + (SOUTH + NORTH if swapped else NORTH + SOUTH))
        await s.page.evaluate(
            "() => {window.clicked = 0; document.addEventListener('click', () => window.clicked++)}"
        )
        assert await s.page.evaluate("window.clicked") == 0
        obs = await s.observe(GOAL)
        assert len(obs.elements) == len(obs.unnumbered) == 1
        label = obs.unnumbered[0]
        assert label.name == "查看出发点"
        assert "北门 9:00 · 暂停开放" in label.row and "南门" not in label.row
        assert "南门" in obs.elements[0].context and "北门" not in obs.elements[0].context
        for limit in (1000, 6200):
            text = make_context(GOAL, obs, TraceMemory(), limit, 7)
            assert len(text) <= limit
            assert "同名文字" in text and "北门 9:00 · 暂停开放" in text
            assert text.count("] button 查看出发点") == 1 and "不要借用" in text
        assert await s.page.evaluate("window.clicked") == 0
        assert submission_issue(GOAL, obs, Action(tool="click", target=obs.elements[0].id))
        # A listener appears later, and the prior hint must immediately disappear.
        await s.page.locator(".entry").evaluate(
            "node => node.addEventListener('click', () => window.clicked++)"
        )
        updated = await s.observe(GOAL)
        assert not updated.unnumbered and len(updated.elements) == 2
        new_id = next(e.id for e in updated.elements if "北门" in e.context)
        assert not submission_issue(GOAL, updated, Action(tool="click", target=new_id))
        assert "未匹配到编号" not in make_context(GOAL, updated, TraceMemory(), 1000, 6)
        assert await s.page.evaluate("window.clicked") == 0


@pytest.mark.parametrize("tool,value", [("click", ""), ("press", "Enter"), ("press", "Space")])
@pytest.mark.parametrize("target", ["北门", "南门"])
async def test_wrong_row_is_rejected_before_browser_dispatch(browser, tool, value, target):
    class ChooseSouth:
        usage = Usage()

        async def decide(self, turn):
            if turn.memory.step:
                return Decision(intent="结束测试", action=Action(tool="stop", value="测试结束"))
            button = next(e for e in turn.obs.elements if "南门" in e.context)
            return Decision(
                intent="点击南门", action=Action(tool=tool, value=value, target=button.id)
            )

    req = RunRequest(goal=f"查看{target}的出发点。", record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as s:
        await s.page.set_content(STYLE + NORTH + SOUTH)
        await s.page.evaluate(
            "() => {window.clicked=0; document.querySelector('button').onclick=()=>window.clicked++}"
        )
        log = TraceCollector()
        result = await AgentLoop("a" * 32, req, log).drive(PlaywrightEnv(s), ChooseSouth())
        allowed = target == "南门"
        assert log.trace[0].outcome == ("ok" if allowed else "precondition")
        assert result.metrics.actions == int(allowed)
        assert await s.page.evaluate("window.clicked") == int(allowed)


@pytest.mark.parametrize("mode", [Mode.DOM, Mode.AX, Mode.VISION])
async def test_observations_without_listener_text_have_no_row_hints(browser, mode):
    req = RunRequest(goal=GOAL, mode=mode, record=False, policy="model")
    async with open_session(browser, Settings(), req, make_world(req.seed)) as s:
        await s.page.set_content(STYLE + NORTH + SOUTH)
        obs = await s.observe(GOAL)
        assert not obs.unnumbered
        assert "同名文字" not in make_context(GOAL, obs, TraceMemory(), 1500, 4)


async def test_opaque_visible_rows_only_without_inferring_the_reason(browser):
    req = RunRequest(goal=GOAL, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as s:
        await s.page.set_content(
            STYLE
            + NORTH.replace(
                "暂停开放",
                """需核对 <span style="opacity:0">暂停开放</span>
                <span aria-hidden="true">隐藏提示</span>
                <span style="position:absolute;left:-9999px">暂停服务</span>""",
            )
            + SOUTH
        )
        obs = await s.observe(GOAL)
        assert len(obs.unnumbered) == 1
        row = obs.unnumbered[0].row
        assert "需核对" in row
        assert not any(word in row for word in ("暂停开放", "隐藏提示", "暂停服务"))
        await s.page.locator(".entry").evaluate("el => el.style.visibility='hidden'")
        assert not (await s.observe(GOAL)).unnumbered


async def test_same_label_requires_a_distinct_enabled_peer(browser):
    req = RunRequest(goal=GOAL, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as s:
        for content in (
            NORTH + NORTH,
            NORTH + SOUTH.replace("<button>", "<button disabled>"),
            NORTH + SOUTH.replace("查看出发点", "查看详情"),
            NORTH.replace("</article>", "<button>查看出发点</button></article>"),
            NORTH.replace("class=entry", 'class=entry style="opacity:0"') + SOUTH,
        ):
            await s.page.set_content(STYLE + content)
            assert not (await s.observe(GOAL)).unnumbered


@pytest.mark.parametrize("mode", [Mode.AUTO, Mode.FUSION])
async def test_natural_question_does_not_need_to_quote_the_name_of_an_action(browser, mode):
    # The user's request is the only cue. The page calls these controls “班期详情”.
    goal = "我想知道远山港几点开船，碰上今日停航就直接回复“今日停航”。"
    req = RunRequest(goal=goal, mode=mode, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.set_content(
            STYLE
            + "<article>远山港 · 今日停航 <span id=closed>班期详情</span></article>"
            + "<article>后海港 · 正常通航 <a href='#b'>班期详情</a></article>"
            + "<article>鹿岛港 · 正常通航 <a href='#c'>班期详情</a></article>"
            + "<article>沙湾港 · 正常通航 <a href='#d'>班期详情</a></article>"
            + "<div><span id=unrelated>另一处说明</span></div>"
        )
        await session.page.evaluate(
            "() => {window.clicked=0; document.addEventListener('click', () => window.clicked++)}"
        )
        obs = await session.observe(goal)
        assert not obs.truncated and len(obs.elements) == 3
        assert len(obs.unnumbered) == 1 and "远山港" in obs.unnumbered[0].row
        assert bool(obs.image) == (mode == Mode.FUSION)
        forced = await session.observe(goal, force_vision=True)
        assert forced.image and "vision" in forced.channels
        assert "finish" in make_context(goal, obs, TraceMemory(), 1200, 6)
        assert all(
            submission_issue(goal, obs, Action(tool="click", target=e.id)) for e in obs.elements
        )
        assert not await session.page.locator("#unrelated").get_attribute("data-webpilot-id")
        assert await session.page.evaluate("window.clicked") == 0

        # The same plain text can become an actual control. Do not perpetuate
        # an obsolete absence hint, even when the user didn't mention the label.
        await session.page.locator("#closed").evaluate(
            """el => {
              el.parentElement.firstChild.nodeValue='远山港 · 正常通航 ';
              el.addEventListener('click', () => {});
            }"""
        )
        fresh = await session.observe(goal)
        assert fresh.image and "vision" in fresh.channels
        assert not fresh.unnumbered and any(
            e.listener and "远山港" in e.context for e in fresh.elements
        )
        assert "目标“远山港”所在行显示" not in make_context(goal, fresh, TraceMemory(), 1200, 5)
        assert await session.page.evaluate("window.clicked") == 0


@pytest.mark.parametrize(
    "goal,extra,vision",
    [
        ("查询后海港的班次。", "", False),
        ("我想知道远山港几点能走。", "", True),
        ("查询后海港的图标。", "", True),
        ("查询后海港的班次。", "<canvas width='100' height='100'></canvas>", True),
        ("查询后海港的班次。", "<button>更多</button>" * 3, True),
        ("比较后海港和远山港的班次。", "", True),
        ("查询远山港的班次，若今日停航，只回答“今日停航”。", "", False),
    ],
)
async def test_only_resolved_repetition_can_avoid_the_auto_screenshot(browser, goal, extra, vision):
    req = RunRequest(goal=goal, record=True)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.set_content(
            STYLE
            + "<article>远山港 · 今日停航 <span>班期详情</span></article>"
            + "".join(
                f"<article>{name} · 正常通航 <button>班期详情</button></article>"
                for name in ("后海港", "鹿岛港", "沙湾港")
            )
            + extra
        )
        obs = await session.observe(goal)
        assert bool(obs.image) == vision and ("vision" in obs.channels) == vision
        assert obs.preview  # Human playback is independent of the planner's image budget.
        if not vision:
            assert "目标所在行" in obs.rationale


async def test_repeated_plain_text_cannot_invent_a_group_without_an_active_peer(browser):
    goal = "我想知道远山港几点开船，碰上今日停航就直接回复“今日停航”。"
    req = RunRequest(goal=goal, record=False)
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        for control in ("<span>班期详情</span>", "<button disabled>班期详情</button>"):
            await session.page.set_content(
                STYLE
                + "<article>远山港 · 今日停航 <span>班期详情</span></article>"
                + f"<article>后海港 · 正常通航 {control}</article>"
            )
            obs = await session.observe(goal)
            assert not obs.unnumbered and not any(e.listener for e in obs.elements)
            assert not await session.page.locator("span[data-webpilot-id]").count()


@pytest.mark.parametrize("disabled", [True, False])
async def test_numbered_directory_evidence_tracks_availability_and_deactivation(browser, disabled):
    goal = "能不能帮我看看青云书院今晚几点开门？若已标明内部维修，告诉我“内部维修”。"
    req = RunRequest(goal=goal, record=False)
    link = '<a href="/hall/d">入场信息</a>'
    unavailable = "<button disabled>入场信息</button>"
    state, control = ("内部维修", unavailable) if disabled else ("正常开放", link)
    site = f"<article><b>青云书院</b><span>{state}</span>{control}</article>" + "".join(
        f'<article><b>{name}</b><span>正常开放</span><a href="/hall/{i}">入场信息</a></article>'
        for i, name in enumerate(("清泉书院", "江岸书院", "楠竹书院"))
    )
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.set_content(STYLE + site)
        obs = await session.observe(goal)
        assert not obs.unnumbered and not obs.image
        assert obs.elements[0].disabled is disabled
        assert submission_issue(goal, obs, Action(tool="click", target=2))
        memo = TraceMemory(goal=goal)
        hint = make_context(goal, obs, memo, 6200, 5)
        assert ("用 finish 提交答案" in hint) is disabled
        if not disabled:
            assert "在 [1] 所在行" in hint
        await session.page.set_content(STYLE + site.replace(state, "非内部维修", 1))
        obs = await session.observe(goal)
        assert "用 finish 提交答案" not in make_context(goal, obs, memo, 6200, 5)
        if disabled:
            assert obs.image


@pytest.mark.parametrize("role", ["", ' role="group"'])
async def test_definition_list_has_one_visible_term_per_group_and_never_creates_clicks(
    browser, role
):
    goal = "查询青云书院新区的闭馆时间。如果内部维修，回复“内部维修”。"
    req = RunRequest(goal=goal, record=False)
    block = f"<div{role}><dt>青云书院新区</dt><dd>内部维修</dd><dd><span>查看详情</span></dd></div>"
    other = "".join(
        f'<div{role}><dt>{name}</dt><dd>正常开放</dd><dd><a href="/places/{i}">查看详情</a></dd></div>'
        for i, name in enumerate(("悦读书房", "青云书院", "海文书院"))
    )
    async with open_session(browser, Settings(), req, make_world(req.seed)) as session:
        await session.page.set_content("<dl>" + block + other + "</dl>")
        obs = await session.observe(goal)
        assert len(obs.elements) == 3 and len(obs.unnumbered) == 1
        assert obs.unnumbered[0].row == "青云书院新区 内部维修 查看详情"
        assert not obs.image
        assert "用 finish 提交答案" in make_context(goal, obs, TraceMemory(goal=goal), 6200, 5)
        await session.page.set_content(
            "<dl>" + block.replace("<dt>", "<dt>内城区</dt><dt>") + other + "</dl>"
        )
        assert not (await session.observe(goal)).unnumbered
