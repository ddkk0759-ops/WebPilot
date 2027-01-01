import io
import json

import pytest
from PIL import Image
from playwright.async_api import TimeoutError as PlaywrightTimeout

from webpilot.agent.context import make_context
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import parse_move
from webpilot.agent.planner import PlannerError
from webpilot.browser.perception import PageChanged, choose_channels
from webpilot.browser.session import open_session
from webpilot.browser.vision import annotate_colors, dominant_color
from webpilot.config import LAB_ORIGIN, Settings
from webpilot.lab.intent import parse_goal
from webpilot.lab.verify import mentions
from webpilot.lab.world import make_world
from webpilot.models import Action, Box, Element, Mode, Observation, RunRequest
from webpilot.runtime import PlaywrightEnv


@pytest.mark.parametrize(
    "wrong", ["1,149", "149.01", "0.149", "-149", "− ¥149", "¥ - 149", "1149", "1490"]
)
def test_amount_must_be_exact_and_positive(wrong):
    assert not mentions("小计" + wrong + "元", 149)
    assert mentions("共 ¥1,149.00 元", 1149)
    assert mentions("减免¥40，实际支付￥398", 398)


@pytest.mark.parametrize(
    "goal",
    [
        "帮我把九件晨光露营灯加入购物袋",
        "将 0 件晨光露营灯加入购物袋",
        "将1.5件晨光露营灯加入购物袋",
        "查询订单 QY-1042 与 QY-3715",
        "预约 2 个山野观星名额，周日 20:30",
        "两件晨光露营灯，加入购物袋一件",
    ],
)
def test_unsupported_conditions_are_not_silently_replaced(goal):
    assert parse_goal(goal) is None


def test_selector_corrections_are_logged_and_ambiguous_values_rejected():
    obs = Observation(
        url="https://test.invalid",
        title="弹窗",
        modal=True,
        elements=[Element(id=1, role="button", name="知道了")],
        channels=["dom", "ax"],
    )
    raw = {"intent": "处理提示", "tool": "click", "target": "1", "value": "知道了"}
    decision = parse_move(json.dumps(raw), obs)
    assert decision.adaptation
    assert decision.action == Action(tool="click", target=1)
    context = make_context("打开目录", obs, TraceMemory(), 6000, 8)
    assert "弹窗" in context and "背景暂时不可操作" in context
    obs.elements.append(Element(id=2, role="button", name="知道了"))
    with pytest.raises(PlannerError):
        parse_move(json.dumps(raw), obs)
    for value in [True, False, 1.0, 1.5, "-1"]:
        with pytest.raises(PlannerError):
            parse_move(json.dumps({**raw, "target": value, "value": ""}), obs)


def test_visual_metadata_must_come_from_the_current_image_and_not_a_single_guess():
    box = Box(x=1, y=1, width=48, height=48)
    item = Element(id=1, name="色样 1", role="button", box=box)
    other = Element(id=2, name="色样 2", role="button", box=box.model_copy(update={"x": 51}))
    white = Image.new("RGB", (100, 52), "white")
    assert not dominant_color(white, item)
    frame = Image.new("RGB", (100, 52), "#2869df")
    assert dominant_color(frame, item) == "蓝色"
    data = io.BytesIO()
    frame.save(data, format="JPEG")
    obs = Observation(
        url="https://test.invalid",
        title="色样",
        width=100,
        height=52,
        elements=[item, other],
        image=data.getvalue(),
        channels=["dom", "vision"],
    )
    annotate_colors(obs, "选择蓝色")
    assert not item.visual_color and not other.visual_color
    assert not dominant_color(frame, item.model_copy(update={"visible": False}))


@pytest.mark.parametrize("error", [PlaywrightTimeout("timeout"), PageChanged("transition")])
async def test_transient_verification_problems_feed_back_to_the_planner(monkeypatch, error):
    async def unstable(*args):
        raise error

    monkeypatch.setattr("webpilot.runtime.verify", unstable)
    env = PlaywrightEnv(type("Session", (), {"request": RunRequest(goal="读取回执")})())
    result = await env.verify(Observation(url="https://test.invalid", title="结果"), "答案")
    assert result.independent and not result.passed
    assert "重新观察" in result.detail


@pytest.mark.browser
@pytest.mark.parametrize("seed", [120, 121, 122])
async def test_pixel_grounding_corrects_mismatch_and_stops_sending_images(browser, seed):
    req = RunRequest(goal="选蓝色款，把两件加入购物袋", record=False)
    world = make_world(seed)
    async with open_session(browser, Settings(), req, world) as session:
        await session.page.goto(LAB_ORIGIN + "/product/mist")
        obs = await session.observe(req.goal)
        detected = [e for e in obs.elements if e.visual_color]
        assert [e.visual_color for e in detected] == world.product("云岫轻量帐篷").swatches
        wrong = next(e for e in detected if e.visual_color == "绿色")
        assert (await session.execute(Action(tool="click", target=wrong.id), obs)).ok
        state = await session.observe(req.goal)
        assert state.image and "目标不同" in state.rationale
        for mode in [Mode.DOM, Mode.AX]:
            assert "vision" not in choose_channels(mode, req.goal, state.elements, state.text)[0]
        chosen = next(e for e in state.elements if e.visual_color == "蓝色")
        context = make_context(req.goal, state, TraceMemory(), 6000, 12)
        assert f"[{chosen.id}] 最接近蓝色" in context and "不符" in context
        assert (await session.execute(Action(tool="click", target=chosen.id), state)).ok
        confirmed = await session.observe(req.goal)
        assert not confirmed.image and "vision" not in confirmed.channels
        assert "蓝色已选中" in make_context(req.goal, confirmed, TraceMemory(), 6000, 10)


def test_vision_input_cannot_consult_hidden_text_for_notes_tabs_or_action_repair():
    from webpilot.models import Decision, Outcome, Tab

    obs = Observation(
        url="https://test.invalid",
        title="仅结构中可见的标题",
        text="优惠码 NOT-FOR-MODEL",
        ax="当前控件 UNIQUE",
        channels=["vision"],
        image=b"jpeg",
        tabs=[Tab(id=i, title=f"隐藏页签{i}", current=i == 1) for i in [1, 2]],
        elements=[Element(id=1, role="combobox", name="数量", options=["1", "2"])],
    )
    memory = TraceMemory()
    memory.remember(
        obs,
        Decision(action=Action(tool="wait"), note="我看到了 42", intent="读图"),
        Outcome(ok=True, detail="已完成"),
    )
    assert not memory.facts
    text = make_context("阅读商品信息", obs, memory, 6200, 5)
    assert "未经核验的截图摘录 我看到了 42" in text and "标签页 1 当前" in text
    for secret in ["隐藏页签", "UNIQUE", "NOT-FOR-MODEL", "仅结构中", "数量"]:
        assert secret not in text
    move = {"intent": "调整", "tool": "click", "target": 1, "value": "2"}
    with pytest.raises(PlannerError):
        parse_move(json.dumps(move), obs)


@pytest.mark.browser
@pytest.mark.parametrize("mode", [Mode.DOM, Mode.AX, Mode.AUTO])
async def test_end_of_long_results_reachable_after_scroll(browser, mode):
    request = RunRequest(goal="到列表末尾查看最后一条", mode=mode, record=False)
    async with open_session(browser, Settings(), request, make_world(42)) as session:
        page = session.page
        await page.set_content(
            "<html><body>"
            + "".join(
                f'<div style="height:80px"><p>记录内容 {i} 号</p>'
                f'<button value="{i}">条目 {i}</button></div>'
                for i in range(360)
            )
            + "<p>末尾标记 85177</p></body></html>"
        )
        await page.evaluate(
            "() => document.addEventListener('click', e => document.title = e.target.value)"
        )
        top = await session.observe(request.goal)
        assert top.truncated and len(top.elements) <= 180
        assert not any(e.name == "条目 359" for e in top.elements)
        await page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
        bottom = await session.observe(request.goal)
        assert bottom.truncated and len(bottom.elements) <= 180
        entry = next(e for e in bottom.elements if e.name == "条目 359")
        assert entry.visible and top.fingerprint != bottom.fingerprint
        ctx = make_context(request.goal, bottom, TraceMemory(), 2100, 5)
        assert "末尾标记 85177" in ctx and f"[{entry.id}]" in ctx
        result = await session.execute(Action(tool="click", target=entry.id), bottom)
        assert result.ok and await page.title() == "359"
