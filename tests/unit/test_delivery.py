"""An order reference authorizes neither a lookup nor disclosure by itself."""

import pytest

from webpilot.lab.answers import delivery_matches
from webpilot.lab.delivery import ALL, BASIC, LABELS
from webpilot.lab.intent import EXPECTED, parse_goal, prepare_request
from webpilot.lab.preview import PreviewRequest, preview_goal
from webpilot.lab.verify import evaluate_lab
from webpilot.lab.world import make_world, render_page
from webpilot.models import RunRequest


@pytest.mark.parametrize(
    ("goal", "number", "fields"),
    [
        ("请帮忙看看 qy-2208", "QY-2208", BASIC),
        ("帮我查下订单号 QY-1042 的物流。", "QY-1042", BASIC),
        ("查 QY-1042，别显示取件码", "QY-1042", BASIC),
        ("只查订单 QY-1042 的物流状态，别显示取件码", "QY-1042", ("state",)),
        ("查询 QY-2208 的状态和日期，不含取件码", "QY-2208", BASIC),
        ("查 QY-1042 的物流，回答预计送达日期和物流状态，不需要取件码。", "QY-1042", BASIC),
        ("ＱＹ－２２０８ 什么时候到？", "QY-2208", ("date",)),
        ("订单QY-2208几号送达", "QY-2208", ("date",)),
        ("QY-1042 取件码是多少?", "QY-1042", ("pickup",)),
        ("QY-3715 到哪了", "QY-3715", ("state",)),
        ("请查QY-3715的取件码、物流状态", "QY-3715", ("state", "pickup")),
        ("告诉我QY-1042的取件码和送达日期", "QY-1042", ("date", "pickup")),
        ("查询订单 QY-1042 的物流，回答物流状态、预计送达日期和取件码。", "QY-1042", ALL),
    ],
)
def test_fields_are_positive_canonical_and_disclosed_in_preview(goal, number, fields):
    case = prepare_request(RunRequest(goal=goal))
    want = parse_goal(case.goal)
    assert want.order == number and want.delivery == fields
    info = preview_goal(PreviewRequest(goal=goal))
    assert info.intent == want and not info.operations
    assert info.fields["只查询"] == "、".join(LABELS[key] for key in fields)
    assert ("导出的回放" in info.note) == ("pickup" in fields)


@pytest.mark.parametrize(
    "goal",
    [
        "QY-1042",
        "QY-1042 取件码",
        "订单 QY-1042，别显示取件码",
        "我提供了 QY-1042，请别查询",
        "请勿查询 QY-1042",
        "别看 QY-1042 的物流状态",
        "QY-1042 暂时不需要查",
        "QY-1042 不允许显示取件码",
        "不查单号 QY-1042",
        "请解释「查 QY-1042 的取件码」",
        "我已经查询 QY-1042",
        "如果查 QY-1042 会怎样",
        "查询订单 QY-1042 和 QY-3715",
        "查QY-1042、QY-1042",
        "请查QY-1042的取件码，不要显示取件码",
        "查询QY-1042 的取件码，等我确认才显示",
        "查QY-1042的状态和状态",
        "查询QY-1042的地址",
        "查QY-1042的状态，把青湖水壶加购",
        "查询 QY-10420",
        "查QY1042",
        "看 QY-1042 的物流，不展示日期",
        "告诉我QY-1042的订单内容，但不要取件码",
        "只查QY-1042的状态，不查取件码和日期",
    ],
)
def test_unclear_or_declined_reference_never_starts_a_store_run(goal):
    assert parse_goal(goal) is None
    info = preview_goal(PreviewRequest(goal=goal))
    assert not info.intent and not info.operations and not info.clarification
    assert info.title == "不会发起订单查询"
    for policy in ("local", "model"):
        with pytest.raises(ValueError, match="未发起订单查询"):
            prepare_request(RunRequest(goal=goal, policy=policy))
    # IDs belonging to an independent read-only site are outside this grammar.
    external = RunRequest(goal=goal, policy="model", start_url="https://example.org")
    assert prepare_request(external) == external


def test_default_documents_never_contain_any_orders():
    for seed in (0, 1, 42, 1234):
        world = make_world(seed)
        page = render_page(world).decode()
        assert '"orders"' not in page
        for order in world.orders:
            assert all(value not in page for value in (order.number, order.date, order.pickup))


def test_restricted_response_cannot_include_an_extra_or_contradictory_claim():
    world = make_world(42)
    order = world.order("QY-1042")
    want = parse_goal("只查 QY-1042 的物流状态")
    for response in ("派送中", "QY-1042 物流状态：派送中。", "订单 QY-1042 的物流状态为派送中"):
        check = evaluate_lab(want, world, response, "QY-1042 物流状态 派送中", "/orders", {}, set())
        assert check.passed
        assert check.evidence == [order.number, order.state]
    for reply in (
        f"派送中，取件码 {order.pickup}",
        f"派送中 {order.pickup}",
        f"派送中 {order.date}",
        "派送中，运输中",
        "派送中，派送中",
        "并非派送中",
        "QY-3715 派送中",
        "派送中，取件码为空",
        "已签收",
        "派送中或运输中",
        f"{order.product} 派送中",
    ):
        assert not delivery_matches(reply, order, want.delivery)
    assert not delivery_matches("派送中", order, EXPECTED["tracking"].delivery)


def test_partial_two_field_replies_require_exact_value_and_label():
    order = make_world(91).order("QY-2208")
    for reply in (f"预计{order.date}送达，物流状态：运输中", f"运输中，预计送达 {order.date}"):
        assert delivery_matches(reply, order, BASIC)
    for reply in (f"未到{order.date}，运输中", f"预计{order.date}", "运输中，预计3月30日"):
        assert not delivery_matches(reply, order, BASIC)
    assert delivery_matches(f"取件码是{order.pickup}", order, ("pickup",))
    assert not delivery_matches(order.pickup, order, ("pickup",))
    assert not delivery_matches("取件码是000000", order, ("pickup",))
