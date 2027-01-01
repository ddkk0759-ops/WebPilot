import json

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from webpilot.agent.context import Turn, constraints, make_context
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import ModelPlanner, model_payload, parse_move, price
from webpilot.agent.planner import PlannerError
from webpilot.browser.perception import choose_channels, fingerprint
from webpilot.config import ModelConfig
from webpilot.models import Action, Decision, Element, Mode, Observation, Outcome, Tool, Usage


def page(text="商品目录", idx=1):
    obs = Observation(
        url="https://example.org/",
        title="清单",
        text=text,
        ax="目录",
        elements=[Element(id=idx, ref=f"ax:e{idx}", role="link", name="更多")],
        channels=["dom", "ax"],
    )
    obs.fingerprint = fingerprint(obs)
    return obs


def test_name_subtotal_only_on_a_visible_receipt_when_requested():
    from webpilot.config import LAB_ORIGIN

    goal = "选最便宜的背包，加入购物袋，回答商品名称和小计。"
    obs = page("单价 ¥369 商品小计 ¥738 应付金额 ¥738")
    instruction = "金额前写明“小计”"
    assert instruction not in constraints(goal, obs, TraceMemory())
    obs.url = LAB_ORIGIN + "/bag"
    hint = constraints(goal, obs, TraceMemory())
    assert instruction in hint and "738" not in hint and "369" not in hint
    assert "同时回答商品名称" in hint
    assert "同时回答所选颜色" in constraints("回答所选颜色和小计", obs, TraceMemory())
    assert "同时回答" not in constraints("回答小计", obs, TraceMemory())
    for different in ("回答减免和应付金额", "回答小计，只写数字", "不用回答小计"):
        assert instruction not in constraints(different, obs, TraceMemory())
    obs.channels = ["vision"]
    assert instruction not in constraints(goal, obs, TraceMemory())
    obs.channels = ["dom"]
    obs.text = "正在加载"
    assert instruction not in constraints(goal, obs, TraceMemory())


def move(idx=1, note=""):
    return Decision(action=Action(tool="click", target=idx), intent="下一页", note=note)


def turn(image=False):
    obs = page()
    if image:
        obs.image = b"jpeg"
        obs.channels.append("vision")
    return Turn("选商品", obs, TraceMemory(), 12, 20000, "网页数据")


@pytest.mark.parametrize(
    "payload",
    [
        {"tool": "eval", "value": "not-a-tool"},
        {"tool": "click"},
        {"tool": "click", "target": 0},
        {"tool": "click", "target": 7, "value": "x"},
        {"tool": "fill", "value": "text"},
        {"tool": "press", "value": "Control+L"},
        {"tool": "back", "target": 4},
        {"tool": "scroll", "value": "side"},
        {"tool": "finish", "value": " "},
        {"tool": "check", "target": 1, "value": "maybe"},
        {"tool": "wait", "selector": "*"},
    ],
)
def test_invalid_tools(payload):
    with pytest.raises(ValidationError):
        Action.model_validate(payload)


def test_loop_signature_ignores_transient_references():
    memory = TraceMemory()
    first = page(idx=1)
    memory.remember(first, move(), Outcome(ok=True, detail="无变化", changed=False))
    replaced = page(idx=29)
    assert first.fingerprint == replaced.fingerprint
    assert memory.loop(move(29).action, replaced)
    replaced.elements[0].value = "新内容"
    replaced.fingerprint = fingerprint(replaced)
    assert not memory.loop(move(29).action, replaced)


def test_cycle_has_to_repeat_before_block():
    memory = TraceMemory()
    for text in ["一", "二", "一", "二"]:
        state = page(text)
        assert not memory.loop(move().action, state)
        memory.remember(state, move(), Outcome(ok=True, detail="已跳转", changed=True))
    assert "2" in memory.loop(move().action, page("一"))
    assert not memory.loop(Action(tool="finish", value="完成"), page("一"))


def test_retains_grounded_facts_compresses_old_steps_and_bounds_context():
    memory = TraceMemory()
    for i in range(30):
        obs = page("优惠码 HIKE867" if not i else str(i))
        memory.remember(
            obs,
            move(note="HIKE867" if not i else "不存在的记录"),
            Outcome(ok=True, detail="进入页面", changed=True),
        )
    assert len(memory.recent) == 5 and memory.compressions == 25
    assert "HIKE867" in memory.facts
    assert "不存在的记录" not in memory.facts
    obs = page("无关的超长网页" * 2000)
    obs.elements.extend(Element(id=i, name="链接" * 40, role="link") for i in range(2, 50))
    obs.elements.append(Element(id=50, name="目标商品", role="link"))
    context = make_context("加入目标商品", obs, memory, 1200, 5)
    assert len(context) <= 1200 and "HIKE867" in context and "[50]" in context


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("auto", ["dom", "ax", "vision"]),
        ("vision", ["vision"]),
        ("dom", ["dom"]),
        ("ax", ["ax"]),
        ("fusion", ["dom", "ax", "vision"]),
    ],
)
def test_visual_routing_respects_ablation(mode, expected):
    choices = [Element(id=i, role="button", name=f"色样 {i}") for i in [1, 2, 3]]
    assert choose_channels(Mode(mode), "挑橙色", choices, "请选择色样")[0] == expected
    assert choose_channels(Mode.AUTO, "挑橙色", choices, "已选橙色")[0] == ["dom", "ax"]


def test_vision_mode_context_does_not_leak_dom():
    obs = page("secret-page-text")
    obs.channels = ["vision"]
    obs.image = b"x"
    context = make_context("task", obs, TraceMemory(), 3000, 5)
    assert "secret-page-text" not in context and "更多" not in context
    assert "截图" in context


def test_dropdown_adaptation_only_for_exact_options():
    obs = page()
    obs.elements[0] = Element(id=1, role="combobox", name="数量", options=["1", "2"])
    raw = json.dumps(dict(tool="click", target=1, value="2", intent="调整数量"))
    decision = parse_move(raw, obs)
    assert decision.action.tool == Tool.SELECT and decision.adaptation
    obs.elements[0].disabled = True
    with pytest.raises(PlannerError):
        parse_move(raw, obs)
    with pytest.raises(PlannerError):
        parse_move(raw, page())


def test_payload_has_real_image_only_when_requested_and_no_key():
    cfg = ModelConfig(api_key=SecretStr("do-not-print"))
    body, _ = model_payload(turn(image=True), cfg)
    content = body["messages"][-1]["content"]
    assert content[-1]["image_url"]["url"] == "data:image/jpeg;base64,anBlZw=="
    assert "do-not-print" not in str(body)
    body, _ = model_payload(turn(), cfg)
    assert isinstance(body["messages"][-1]["content"], str)
    with pytest.raises(PlannerError, match="Token"):
        model_payload(Turn("goal", page(), TraceMemory(), 1, 5, "context"), cfg)


async def test_model_transport_cost_and_estimate():
    data = {
        "choices": [{"message": {"content": '{"tool":"click","intent":"go","target":1}'}}],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 80},
    }

    def respond(request):
        assert request.headers["Authorization"] == "Bearer secret"
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(200, json=data)

    cfg = ModelConfig(
        base_url="https://example.org/v1",
        api_key=SecretStr("secret"),
        input_price=2.0,
        output_price=8.0,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        planner = ModelPlanner(cfg, client)
        decision = await planner.decide(turn())
        assert decision.action.target == 1
        assert planner.usage.cost_usd == pytest.approx(0.00304)
        assert not planner.usage.estimated
        data.pop("usage")
        await planner.decide(turn(True))
        assert planner.usage.estimated and planner.usage.images == 1


async def test_bad_model_output_preserves_usage():
    data = {
        "choices": [{"message": {"content": "wrong"}}],
        "usage": {"prompt_tokens": 750, "completion_tokens": 18},
    }
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=data))
    async with httpx.AsyncClient(transport=transport) as client:
        planner = ModelPlanner(ModelConfig(), client)
        with pytest.raises(PlannerError):
            await planner.decide(turn())
        assert planner.usage.tokens == 768 and planner.usage.calls == 1


def test_unknown_pricing_never_reported_as_free():
    assert price(ModelConfig(), 200, 300) == 0
    cfg = ModelConfig(base_url="https://example.org/v1")
    assert price(cfg, 200, 300) is None
    total = Usage()
    total.add(Usage(cost_usd=None, calls=1))
    total.add(Usage(cost_usd=0.2, calls=1))
    assert total.cost_usd is None and total.calls == 2


def test_model_exposes_safe_repairs_and_rejects_ambiguous_commands():
    normalized = parse_move('{"tool":"click","target":"3","plan":"打开商品","intent":"查看"}')
    assert normalized.action == Action(tool="click", target=3)
    assert normalized.plan == ["打开商品"]
    assert "计划" in normalized.adaptation and "编号" in normalized.adaptation
    for name, raw in [
        ("同名字段", '{"tool":"click","target":1,"intent":"查看","tool":"back"}'),
        ("同名字段", '{"tool":"click","intent":"查看","target":1,"target":2}'),
        ("只允许", '{"tool":"click","target":1,"intent":"查看","finish":"完成"}'),
        ("数组", '{"tool":"wait","intent":"等待","plan":[{"copy": "random"}]}'),
        ("JSON", '{"tool":"click"'),
    ]:
        with pytest.raises(PlannerError, match=name):
            parse_move(raw)
