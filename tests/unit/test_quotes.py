"""A price question is read-only, including when the amount exceeds a budget."""

import pytest

from webpilot.lab.intent import Intent, parse_goal
from webpilot.lab.preview import PreviewRequest, preview_goal
from webpilot.lab.writes import WriteGuard


@pytest.mark.parametrize(
    ("goal", "count", "unit", "total"),
    [
        ("青湖水壶多少钱？", 1, None, None),
        ("查价：青湖水壶。", 1, None, None),
        ("查一下青湖水壶的单价", 1, None, None),
        ("想知道两件青湖水壶一共多少钱", 2, None, None),
        ("请帮我算算 2 个青湖水壶多少钱？", 2, None, None),
        ("只查价：２ 件青湖水壶，合计不超过 250 元", 2, None, 250),
        ("试算「青湖水壶」3件，总价低于 400 元", 3, None, 399),
        ("青湖水壶 8 件的价格，不要加购。", 8, None, None),
        ("帮我看下 1 件青湖水壶的价格，单价不高于 130 元", 1, 130, None),
        ("试算2件青湖水壶，预算258元", 2, None, 258),
    ],
)
def test_unambiguous_quote_has_no_write_permission(goal, count, unit, total):
    expected = Intent(
        kind="quote", products=("青湖水壶",), quantity=count, limit=unit, total_limit=total
    )
    assert parse_goal(goal) == expected == WriteGuard(goal).want
    p = preview_goal(PreviewRequest(goal=goal))
    assert p.intent == expected and not p.operations
    assert p.fields["操作范围"] == "只读查价" and p.fields["试算数量"] == f"{count} 件"
    assert not p.estimate
    assert "129 元" not in p.note


@pytest.mark.parametrize(
    "goal",
    [
        "询价 0 件青湖水壶",
        "查价9件青湖水壶",
        "加购两件青湖水壶的价格",
        "试算两到三件青湖水壶",
        "查价青湖水壶和晨光露营灯",
        "查价2件青湖水壶3件",
        "试算蓝色青湖水壶",
        "查价青湖水壶，250元以内",
        "查价青湖水壶，便宜就加购",
        "先查价青湖水壶再付款",
        "查价：青湖水壶，应付多少钱",
        "加购青湖水壶多少钱",
        "试算加购两件青湖水壶的价格",
        "试算两件青湖水壶，单价不超过0.2元",
        "查价-1个青湖水壶",
        "只查价：1件青湖水壶，预算300美元",
        "只查价：2件青湖水壶，预算300元，若有货加购",
        "查询青湖水壶2件的折后价格",
        "询价两件青湖水壶，含运费",
        "查价青湖水壶，若单价不超过250元则加购",
    ],
)
def test_no_relaxed_authorisation_or_guessing_for_mixed_requests(goal):
    assert parse_goal(goal) is None and WriteGuard(goal).want is None
    assert not preview_goal(PreviewRequest(goal=goal)).operations


@pytest.mark.parametrize(
    "goal",
    [
        "请加购 2 件青湖水壶，共250元以内",
        "请加购青湖水壶，单价低于130元",
        "把一件晨光露营灯放进购物车",
        "加购两件青湖水壶的价格",
    ],
)
def test_explicit_price_draft_never_has_an_action_and_preserves_item_count_and_limits(goal):
    p = preview_goal(PreviewRequest(goal=goal))
    option = p.estimate
    assert option and "查价" in option.label
    q = preview_goal(PreviewRequest(goal=option.goal))
    assert q.intent and q.intent.kind == "quote" and not q.operations and not q.estimate
    if p.intent:
        assert p.intent.model_copy(update={"kind": "quote"}) == q.intent
    else:
        assert q.intent.products == ("青湖水壶",) and q.intent.quantity == 2


@pytest.mark.parametrize(
    "goal",
    [
        "不要加购两件青湖水壶",
        "把两件青湖水壶加入购物袋，250元以内",
        "给我预约山野观星两位，周六",
        "把两件云岫轻量帐篷的蓝色款加入购物袋",
        "加购两件岩脊登山杖，使用优惠码",
        "加购青湖水壶，等我确认",
        "加购青湖水壶的说明",
    ],
)
def test_no_rewrite_of_a_condition_or_variant(goal):
    assert preview_goal(PreviewRequest(goal=goal)).estimate is None
