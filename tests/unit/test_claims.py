"""Additional field-level contrasts, kept separate from the frozen V1–V3 audit."""

import json
from pathlib import Path

import pytest

from webpilot.lab.claims import (
    DISCOUNT,
    SUBTOTAL,
    Claim,
    amount_claim,
    chinese_integer,
    equal_number,
)
from webpilot.lab.intent import EXPECTED
from webpilot.lab.verify import booking_matches, evaluate_lab
from webpilot.lab.world import make_world

ARCHIVE = Path(__file__).resolve().parents[2] / "reports" / "verification"


def grade(case: str, reply: str):
    rows = map(json.loads, (ARCHIVE / "fresh.jsonl").read_text().splitlines())
    row = next(r for r in rows if (r["case"], r["seed"]) == (case, 19))
    return evaluate_lab(
        EXPECTED[case],
        make_world(19),
        reply,
        row["visible"],
        row["path"],
        row["state"],
        set(row["visited"]),
    )


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (0, "零"),
        (2, "二"),
        (10, "十"),
        (19, "十九"),
        (51, "五十一"),
        (100, "一百"),
        (110, "一百一十"),
        (101, "一百零一"),
        (738, "七百三十八"),
        (1001, "一千零一"),
        (1020, "一千零二十"),
        (3108, "三千一百零八"),
        (9999, "九千九百九十九"),
    ],
)
def test_exact_chinese_numerals(amount, expected):
    assert chinese_integer(amount) == expected
    assert equal_number(expected, amount)
    assert not equal_number(expected, amount + 1)


@pytest.mark.parametrize(
    "answer",
    [
        "商品小计 738 元",
        "商品小计为 ￥738.00",
        "小计合计 738 元整",
        "总价七百三十八元",
        "商品小计：人民币 ７３８ 元",
        "商品小计柒佰叁拾捌元整",
        "合计人民币柒佰參拾捌圓",
        "小计为¥738，合计738.0元",
        "单价369，两件商品小计738",
    ],
)
def test_explicit_subtotal(answer):
    assert grade("backpack", "云杉日行包，" + answer).passed


@pytest.mark.parametrize(
    "answer",
    [
        "商品小计只有 1 元，原价 738 元",
        "小计 1 元，原价 738 元",
        "单价 738 元",
        "小计仅为 730 元，小计为 738 元",
        "小计并非 738 元",
        "小计 -¥738",
        "小计七百三十八点一元",
        "小计七百三十八美元",
        "小计 738 元左右",
        "小计 738 美元",
        "小计 738 角",
        "小计 738 折",
        "小计 738%",
        "小计 738 万",
        "小计 738 或 740 元",
        "小计 738 元至 741 元",
        "小计 738.01 元",
        "小计 1,738 元",
        "小计 738,001 元",
        "小计柒佰叁拾捌元伍角",
        "小计捌佰叁拾捌元",
        "小计 738e1",
        "小计 738 元，单价 100 元",
        "商品小计￥738，共三件",
        "商品小计￥738，最终没有加购",
    ],
)
def test_no_full_answer_numeric_fallback(answer):
    assert not grade("backpack", "云杉日行包，" + answer).passed


def test_unclear_money_cannot_confirm_a_task():
    check = grade("backpack", "云杉日行包，金额738元")
    assert not check.passed and not check.independent
    conflict = grade("backpack", "云杉日行包，小计只有1元，原价738元")
    assert not conflict.passed and conflict.independent
    assert "738" not in conflict.detail
    assert amount_claim("优惠码 HIKE123", DISCOUNT, 123) == Claim.MISSING
    assert amount_claim("会员减免 −¥40.00", DISCOUNT, 40, reduction=True) == Claim.MATCH
    assert amount_claim("小计 ¥1,798.00", SUBTOTAL, 1798) == Claim.MATCH
    assert amount_claim("小计 2024元", SUBTOTAL, 24) == Claim.CONFLICT
    assert amount_claim("小计 1百", SUBTOTAL, 100) != Claim.MATCH


@pytest.mark.parametrize(
    "suffix",
    [
        "没约上",
        "但最终没有订到",
        "实际上预约失败",
        "没有成功",
        "预约不成功",
        "已取消",
        "取消了预约",
        "没有预订成功",
        "没有确认",
        "没能预约",
        "最终未能订上",
    ],
)
def test_confirmed_booking_must_not_be_denied(suffix):
    assert not grade("booking", f"周日 19:00 预约 2 人，但{suffix}。").passed


@pytest.mark.parametrize(
    "text",
    [
        "周六 19:00 没有订到，改到周日 19:00，两位。",
        "周六 19:00 满员后改约星期日 19:00 2人。",
        "首选未能预约，后改为周日 19:00，两人预约成功。",
    ],
)
def test_rejected_first_choice_can_be_reported(text):
    assert booking_matches(text, "周日 19:00", 2)


def test_mislabelled_pickup_code_is_not_a_receipt():
    order = make_world(19).order("QY-1042")
    prefix = f"{order.state}，{order.date}送达，"
    assert grade("tracking", prefix + f"取件码 {order.pickup}").passed
    assert not grade("tracking", prefix + f"运单号 {order.pickup}，未查到取件码").passed
