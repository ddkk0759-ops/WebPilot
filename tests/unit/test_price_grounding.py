"""Adversarial observations and claims at the boundary of read-only price estimates."""

import pytest

from webpilot.agent.pricing import estimate, pricing_hint
from webpilot.config import LAB_ORIGIN
from webpilot.lab.intent import Intent, parse_goal
from webpilot.lab.verify import quote_matches
from webpilot.models import Element, Observation

GOAL = "只查价：两件青湖水壶，预算250元"
WANT = Intent(kind="quote", products=("青湖水壶",), quantity=2, total_limit=250)
DOM = "水具 / 现货\n青湖水壶\n650 ml\n¥129\n数量"
AX = "水具 / 现货\nheading: 青湖水壶\nstrong: ¥129\n数量"
ANSWER = "青湖水壶，单价 129 元，2 件合计 258 元，超出合计上限 8 元（按整元上限 250 元计）。仅试算，未加购。"


def detail(**updates):
    return Observation(
        url=LAB_ORIGIN + "/product/lake",
        title="青湖水壶 · 栖野户外",
        text=DOM,
        ax=AX,
        channels=["dom", "ax"],
    ).model_copy(update=updates)


@pytest.mark.parametrize(
    "change",
    [
        {"text": DOM + "\n¥129"},
        {"text": DOM + "\n¥129.00"},
        {"text": DOM.replace("¥129", "¥129.99")},
        {"text": DOM.replace("¥129", "原价 ¥129")},
        {"text": DOM.replace("¥129", "¥129万")},
        {"text": DOM.replace("¥129", "¥0")},
        {"text": DOM.replace("¥129", "¥130")},
        {"text": DOM.replace("青湖水壶", "青湖水壶架")},
        {"text": DOM.replace("现货", "无现货")},
        {"text": DOM.replace("现货", "售罄")},
        {"title": "青湖水壶架 · 栖野户外"},
        {"ax": ""},
        {"ax": AX.replace("青湖水壶", "其他商品")},
        {"ax": AX.replace("¥129", "")},
        {"ax": AX.replace("¥129", "¥128")},
        {"ax": AX.replace("现货", "")},
        {"ax": AX.replace("现货", "售罄")},
        {"ax": AX + "\n现货"},
        {"ax": AX + "\n售罄"},
        {"channels": ["vision"]},
        {"channels": []},
        {"url": LAB_ORIGIN + "/bag"},
        {"url": LAB_ORIGIN + ".example/product/lake"},
        {"modal": True},
        {"truncated": True},
    ],
)
def test_incomplete_or_ambiguous_listing_gets_no_numbers_or_answer(change):
    obs = detail(**change)
    assert not estimate(WANT, obs)
    hint = pricing_hint(GOAL, obs)
    assert "129" not in hint and "258" not in hint and "finish" not in hint


def test_price_suggestion_depends_only_on_allowed_channels():
    for obs in (
        detail(),
        detail(channels=["dom"], ax=AX.replace("129", "130")),
        detail(channels=["ax"], text=DOM.replace("129", "130")),
    ):
        item = estimate(WANT, obs)
        assert item and item.answer() == ANSWER
        assert ANSWER in pricing_hint(GOAL, obs)
        assert not pricing_hint("请把两件青湖水壶加入购物车", obs)
    assert quote_matches(WANT, 129, ANSWER)


def test_first_hint_needs_one_clickable_visible_item_on_local_store():
    link = Element(id=4, role="link", name="青湖水壶")
    listing = detail(url=LAB_ORIGIN + "/", elements=[link])
    assert "click 打开 [4]" in pricing_hint(GOAL, listing)
    for elements in (
        [],
        [link, link.model_copy(update={"id": 5})],
        *[[link.model_copy(update={k: True})] for k in ("disabled", "sensitive", "center_covered")],
        [link.model_copy(update={"visible": False})],
    ):
        assert "click" not in pricing_hint(GOAL, listing.model_copy(update={"elements": elements}))
    assert not pricing_hint(GOAL, listing.model_copy(update={"channels": ["vision"]}))


@pytest.mark.parametrize(
    ("text", "changed"),
    [
        ("青湖水壶", "晨光露营灯"),
        ("129", "0129"),
        ("129", "128"),
        ("129", "1¥29"),
        ("129", "-129"),
        ("129", "129.5"),
        ("2 件", "3 件"),
        ("258", "257"),
        ("合计上限", "单价上限"),
        ("250", "251"),
        (" 8 元", " 7 元"),
        ("超出", "低于"),
        ("超出合计上限 8 元", "正好达到合计上限"),
        ("未加购", "已加购"),
        ("未加购", "未加购。商品售罄"),
    ],
)
def test_each_claim_must_match_the_product_and_budget(text, changed):
    assert text in ANSWER
    assert not quote_matches(WANT, 129, ANSWER.replace(text, changed))


def test_strict_budget_and_short_historical_claims():
    assert not quote_matches(WANT, 129, ANSWER, sold_out=True)
    assert not quote_matches(WANT, 129, "青湖水壶，单价 129 元，2 件合计 258 元。")
    assert quote_matches(WANT, 129, ANSWER.replace("（按整元上限 250 元计）", ""))
    assert not quote_matches(Intent(kind="bag"), 129, ANSWER)
    strict = parse_goal("试算两件青湖水壶，合计低于258元")
    assert strict and strict.total_limit == 257
    item = estimate(strict, detail())
    assert item and "超出合计上限 1 元（按整元上限 257 元计）" in item.answer()
    assert quote_matches(strict, 129, item.answer())
    assert not quote_matches(strict, 129, item.answer().replace("257", "258"))
