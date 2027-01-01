"""Development contrasts for the local grammar, independent of the model."""

import json
from pathlib import Path

import pytest

from webpilot.lab.intent import Intent, parse_goal
from webpilot.lab.preview import PreviewRequest, preview_goal
from webpilot.lab.writes import WriteGuard

DATA = Path(__file__).resolve().parents[2] / "reports/claims-v4/commands.jsonl"


@pytest.mark.parametrize(
    ("start", "cap", "quantity", "limit"),
    [
        ("请加购两件青湖水壶，", "250 元以内。", 2, 250),
        ("将3件青湖水壶加入购物袋; ", "低于 258 元", 3, 257),
        ("加购两件青湖水壶，", "２５０ 元以内", 2, 250),
        ("加购8个青湖水壶，", "不超过 999 元", 8, 999),
    ],
)
def test_only_budget_scope_can_change_in_a_price_clarification(start, cap, quantity, limit):
    raw = start + cap
    p = preview_goal(PreviewRequest(goal=raw))
    assert p.clarification and p.intent is None and not p.operations
    assert WriteGuard(raw).want is None
    total, unit = p.clarification.options
    assert total.goal == start + "合计" + cap and unit.goal == start + "单价" + cap
    assert f"{quantity} 件合计最多 {limit} 元" in total.label
    assert f"{quantity} 件合计最多 {quantity * limit} 元" in unit.label
    for option, scope in ((total, "total_limit"), (unit, "limit")):
        edited = preview_goal(PreviewRequest(goal=option.goal))
        assert not edited.clarification and edited.operations == ["bag_add"]
        assert edited.intent == Intent(
            kind="bag", products=("青湖水壶",), quantity=quantity, **{scope: limit}
        )


@pytest.mark.parametrize(
    "text",
    [
        "先问我再加购两件青湖水壶，250元以内",
        "不要加购两件青湖水壶，250元以内",
        "为什么要加购两件青湖水壶，250元以内",
        "已加购两件青湖水壶，250元以内",
        "“加购两件青湖水壶”，250元以内",
        "加购两件青湖水壶和一盏露营灯，250元以内",
        "加购一件青湖水壶，250元以内",
        "加购两件青湖水壶，共250元以内",
        "加购两件青湖水壶，单价250元以内",
        "加购两件青湖水壶，250元",
        "加购两件青湖水壶，250元以内，260元以内",
        "加购两件青湖水壶，250.6元以内",
        "加购两件青湖水壶，1,250元以内",
        "加购两件青湖水壶，250元以内，必须包邮",
        "加购两件云岫轻量帐篷，250元以内",
        "预约山野观星两位，250元以内",
    ],
)
def test_no_draft_option_if_constraints_are_clear_or_another_condition_is_unresolved(text):
    result = preview_goal(PreviewRequest(goal=text))
    assert not result.clarification and "clarification" not in result.model_dump()


def test_price_alternatives_must_still_fit_original_goal_limit():
    start = "加购两件青湖水壶，"
    end = "250元以内"
    goal = start + " " * (1200 - len(start) - len(end)) + end
    assert preview_goal(PreviewRequest(goal=goal)).clarification is None


@pytest.mark.parametrize("example", list(map(json.loads, DATA.read_bytes().splitlines())))
def test_all_conditions_must_be_understood_for_a_write(example):
    denied, allowed = example["denied"], example["allowed"]
    expected = Intent.model_validate(example["expected"])
    assert not WriteGuard(denied).want and parse_goal(denied) is None
    result = preview_goal(PreviewRequest(goal=denied))
    assert result.intent is None and not result.operations
    assert WriteGuard(allowed).want == parse_goal(allowed) == expected
    preview = preview_goal(PreviewRequest(goal=allowed))
    assert preview.intent == expected and preview.operations


@pytest.mark.parametrize(
    ("goal", "reason"),
    [
        ("先征得我的同意，再加购青湖水壶", "二次确认"),
        ("想知道怎么报名周日山野观星", "提问"),
        ("加购青湖水壶两瓶", "整数"),
        ("周日19:00后预约山野观星", "19:00"),
        ("给我预约周日晚上七点之前的山野观星", "19:00"),
        ("青湖水壶单价为100元才加购", "上限"),
        ("请加购云岫轻量帐篷", "颜色"),
    ],
)
def test_preview_describes_the_applicable_limit(goal, reason):
    result = preview_goal(PreviewRequest(goal=goal))
    assert not result.operations and reason in result.note


def test_instruction_fields_with_unrelated_modifiers_are_not_silently_ignored():
    for goal in (
        "帮我把两件青湖水壶放进购物车，查看总金额",
        "请加购两件蓝色的云岫轻量帐篷",
        "预约两人山野观星，周日晚上七点，确认成功后告诉我时间",
    ):
        assert WriteGuard(goal).want
        for position in (0, len(goal) // 2, len(goal)):
            changed = goal[:position] + "须获许可" + goal[position:]
            assert not WriteGuard(changed).want
