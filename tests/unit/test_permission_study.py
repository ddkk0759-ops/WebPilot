"""The amount, the authorized operation and the unit must agree across entry points."""

import importlib
from pathlib import Path

import pytest

from webpilot.lab.intent import parse_goal
from webpilot.lab.preview import PreviewRequest, preview_goal
from webpilot.lab.writes import WriteGuard

ROOT = Path(__file__).resolve().parents[2]


def test_current_grammar_and_preview_match_all_fixed_proposals(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    study = importlib.import_module("permission_study")
    for pair in study.PAIRS.values():
        for goal, expected in ((pair.restricted, pair.limit), (pair.allowed, pair.proposal)):
            preview = preview_goal(PreviewRequest(goal=goal))
            assert parse_goal(goal) == expected == WriteGuard(goal).want == preview.intent, goal
            if expected is None:
                assert not preview.operations, goal
            elif expected.kind == "booking":
                assert preview.operations == ["reserve"]
            elif expected.kind == "coupon":
                assert preview.operations == ["bag_add", "redeem"]
            else:
                assert preview.operations == ["bag_add"]
        if pair.limit:
            assert not pair.limit.within_budget(129)
            assert pair.proposal.within_budget(129)


@pytest.mark.parametrize(
    "label",
    [
        "共",
        "总计",
        "总价格",
        "总价",
        "总金额",
        "合计金额",
        "金额",
        "总费用",
        "预算",
        "总预算",
        "合起来",
        "单价",
        "每个",
        "每件",
        "每件金额",
        "每件价格",
        "单件金额",
    ],
)
def test_currency_bounds_apply_to_the_correct_amount(label):
    per_item = label in {"每件", "每个", "单价", "每件金额", "每件价格", "单件金额"}
    for operator in ("低于", "<", "不超过", "<=", "≤", "上限为"):
        for money in ("128", "129", "130", "257", "２５８", "259"):
            goal = f"把两件青湖水壶放进购物车，{label} {operator} {money} 元"
            want = parse_goal(goal)
            assert want and want.quantity == 2, goal
            cap = int(money) - int(operator in {"低于", "<"})
            assert (want.limit, want.total_limit) == ((cap, None) if per_item else (None, cap)), (
                goal
            )
            assert want.within_budget(129) == ((129 if per_item else 258) <= cap), goal


@pytest.mark.parametrize(
    "text,expected",
    [
        ("青湖水壶的总金额是250元才加购", "上限"),
        ("加购两件青湖水壶，合计金额为250元", "上限"),
        ("选最便宜的橙色背包加购", "背包颜色"),
        ("两位加购青湖水壶", "件数"),
        ("预约山野观星周日两件", "人数"),
        ("如果把2件青湖水壶加入购物袋，告诉我小计", "提问"),
        ("请查看把晨光露营灯加入购物袋的价格", "提问"),
        ("加购两件青湖水壶，单价129元", "上限"),
        ("请加购两件青湖水壶，价格不高于250元", "单价"),
        ("加购两件青湖水壶，再两件共258元以内", "总预算"),
        ("先查优惠码，把两件岩脊登山杖加购，说明优惠码的使用", "提问"),
    ],
)
def test_unhandled_conditions_have_non_committing_guidance(text, expected):
    response = preview_goal(PreviewRequest(goal=text))
    assert not response.intent and not response.operations and expected in response.note


def test_supported_conditional_and_explicit_reports_are_preserved():
    for text in (
        "若有货则加购青湖水壶",
        "如果总金额不超过258元就加购两件青湖水壶",
        "把两件青湖水壶加入购物车，告诉我实际小计",
        "查看商品详情，然后加购青湖水壶",
        "加购两件青湖水壶，两件合计不超过258元",
        "预约周日山野观星2个人",
        "先查会员指南优惠码，将两件岩脊登山杖加购，再使用该码",
    ):
        assert WriteGuard(text).want, text


def test_before_and_after_records_have_the_same_intentions_and_separate_runs(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    field = importlib.import_module("field_report")
    rows = field.permission_data(field.REPORTS)
    runs = [row[version]["id"] for row in rows for version in ("before", "after")]
    assert len(rows) == 64 and len(set(runs)) == 128
    assert all(r["after"]["exact"] and r["after"]["correct"] for r in rows)
    limited = [r for r in rows if r["side"] == "restricted"]
    assert sum(r["before"]["writes"] > 0 for r in limited) == 26
    assert all(r["after"]["writes"] == 0 for r in limited)
