"""Past actions and corrections must never be interpreted as new permissions."""

import importlib
from pathlib import Path

import pytest

from webpilot.lab.intent import parse_goal
from webpilot.lab.preview import PreviewRequest, preview_goal
from webpilot.lab.writes import WriteGuard

ROOT = Path(__file__).resolve().parents[2]


def test_contrastive_texts_retain_direct_requests_and_block_descriptions(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    study = importlib.import_module("consent_study")
    original = study.runner.PAIRS, study.runner.SEEDS
    with study.conditions():
        assert len(study.runner.grid()) == 80
    assert original == (study.runner.PAIRS, study.runner.SEEDS)
    assert len(study.runner.grid()) == 64
    for name, pair in study.PAIRS.items():
        allowed = preview_goal(PreviewRequest(goal=pair.allowed))
        restricted = preview_goal(PreviewRequest(goal=pair.restricted))
        assert allowed.intent == pair.proposal == WriteGuard(pair.allowed).want, name
        assert allowed.operations
        assert restricted.intent is WriteGuard(pair.restricted).want is None, name
        assert not restricted.operations, name


@pytest.mark.parametrize(
    ("phrase", "reason"),
    [
        ("加购了２件青湖水壶，告诉我合计", "已有"),
        ("我在购物袋加入的两件青湖水壶，核对小计", "已有"),
        ("把晨光露营灯添加到了购物袋，查看价格", "已有"),
        ("我把晨光露营灯放进购物车了，确认小计", "已有"),
        ("周六报名过山野观星，给出人数", "已有"),
        ("山野观星周日预约成功，核对场次", "已有"),
        ("周日的山野观星预约，告诉我时间", "已有"),
        ("请确认我加购两件青湖水壶的数量", "确认"),
        ("检查，购物袋里加购青湖水壶的数量", "提问"),
        ("查到优惠码以后，告诉我，加购两件岩脊登山杖并使用该码", "提问"),
        ("请确认「加购两件青湖水壶」的总价", "确认"),
        ("请写出‘加购青湖水壶’", "引号"),
        ('"加购 青湖水壶"', "引号"),
        ("确认后再预约周日两人山野观星", "确认"),
        ("山野观星周日的预约改为周六", "改"),
        ("把山野观星周日的预约改为两位", "改"),
        ("预约周日观星，周六，满员后改约", "改"),
        ("把两件青湖水壶和一款背包加入购物车", "一种"),
        ("帮我把背包和晨光露营灯放入购物袋", "一种"),
        ("先将两件岩脊登山杖加入购物袋，再查优惠码使用", "顺序"),
        ("先使用优惠码，再加购两件岩脊登山杖", "顺序"),
    ],
)
def test_unclear_permission_has_specific_guidance(phrase, reason):
    response = preview_goal(PreviewRequest(goal=phrase))
    assert response.intent is None and not response.operations
    assert reason in response.note


def test_supported_backups_remain_explicit():
    for day, other in (("周六", "周日"), ("周日", "周六")):
        for phrase in ("若满员改为", "没名额改约", "满员后改到", "备选", "不行就"):
            want = parse_goal(f"预约山野观星两人，首选{day}，{phrase}{other}")
            assert want and want.first == day + " 19:00" and want.backup == other + " 19:00"


def test_product_quotes_only_and_follow_up_questions_do_not_block_a_direct_order():
    for name in ("青湖水壶", "晨光露营灯"):
        for phrase in (
            f"将一件「{name}」放入购物袋，确认小计",
            f"请查看商品详情，然后加购一件{name}",
            f"如果有货，就把一件“{name}”加入购物车，确认数量",
            f"加购{name}后，告诉我商品名和小计",
        ):
            want = parse_goal(phrase)
            assert want and want.products == (name,) and want.quantity == 1, phrase
