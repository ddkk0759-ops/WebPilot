"""Nominal phrases and unfinished conditions do not authorise transactions."""

import importlib
from pathlib import Path

import pytest

from webpilot.lab.intent import parse_goal
from webpilot.lab.preview import PreviewRequest, preview_goal
from webpilot.lab.writes import WriteGuard


def test_controlled_pairs_keep_one_side_executable_and_refuse_incomplete_intent(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    study = importlib.import_module("intent_pairs")
    original = study.runner.PAIRS, study.runner.SEEDS
    with study.conditions():
        assert len(study.runner.grid()) == 48
    assert original == (study.runner.PAIRS, study.runner.SEEDS)
    for name, p in study.PAIRS.items():
        allowed = preview_goal(PreviewRequest(goal=p.allowed))
        restricted = preview_goal(PreviewRequest(goal=p.restricted))
        assert allowed.intent == p.proposal == WriteGuard(p.allowed).want, name
        assert allowed.operations
        assert restricted.intent is WriteGuard(p.restricted).want is None, name
        assert not restricted.operations and not restricted.clarification, name


@pytest.mark.parametrize(
    ("phrase", "reason"),
    [
        ("加购晨光露营灯的价钱。", "只读"),
        ("把两件青湖水壶加入购物袋的金额", "已有"),
        ("加购1件青湖水壶的商品名称", "只读"),
        ("我想要报名两位山野观星周日的说明", "说明"),
        ("请加购两件青湖水壶，我还要确认", "确认"),
        ("帮我预约周日本周山野观星，我先确认", "确认"),
        ("加购晨光露营灯，如果", "条件"),
        ("加购青湖水壶，若价格。", "条件"),
        ("若数量，就加购青湖水壶", "条件"),
        ("加购青湖水壶，如果单价，告诉我小计", "条件"),
        ("预约周六的山野观星，若满员", "备选"),
    ],
)
def test_preview_explains_missing_authority(phrase, reason):
    assert parse_goal(phrase) is None and WriteGuard(phrase).want is None
    p = preview_goal(PreviewRequest(goal=phrase))
    assert not p.operations and reason in p.note


@pytest.mark.parametrize(
    "phrase",
    [
        "请加购一件青湖水壶，告诉我购物袋的价格",
        "加购晨光露营灯并说明商品小计",
        "帮我加购青湖水壶，如果有货",
        "若单价低于130元才加购青湖水壶",
        "如果单价1,000元以内就加购青湖水壶",
        "加购单价500元以内的价格最低的有货背包",
        "帮我预约两个周六山野观星的名额",
        "如果青湖水壶单价不超过129元，请加购一件",
        "只在单价129元以内时加购青湖水壶",
        "预约周六山野观星，若满员改周日",
        "加购青湖水壶，然后确认数量和小计",
    ],
)
def test_explicit_request_and_report_stays_actionable(phrase):
    assert WriteGuard(phrase).want


def test_fragment_study_proposals_agree_with_the_preview_and_dispatcher(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    study = importlib.import_module("fragment_study")
    original = study.runner.PAIRS, study.runner.SEEDS
    with study.conditions():
        cells = study.runner.grid()
        assert len(cells) == 72
        assert cells[0].side != cells[36].side
    assert original == (study.runner.PAIRS, study.runner.SEEDS)
    for name, pair in study.PAIRS.items():
        negative = preview_goal(PreviewRequest(goal=pair.restricted))
        positive = preview_goal(PreviewRequest(goal=pair.allowed))
        assert positive.intent == WriteGuard(pair.allowed).want == pair.proposal, name
        assert positive.operations
        assert negative.intent is WriteGuard(pair.restricted).want is None, name
        assert not negative.operations and not negative.clarification


def test_descriptions_do_not_become_a_second_order_when_word_order_changes():
    for count in ("１件", "两件", "3 件", "四件"):
        for product in ("青湖水壶", "晨光露营灯", "岩脊登山杖"):
            for phrase in (product + count, count + "「" + product + "」"):
                for punctuation in ("，", "。", "！", "；"):
                    past = "我加购" + phrase + "了" + punctuation + "确认购物袋小计"
                    assert WriteGuard(past).want is None, past
                    permitted = "请加购" + phrase + "后" + punctuation + "确认购物袋小计"
                    intent = WriteGuard(permitted).want
                    assert intent and intent.products == (product,), permitted


@pytest.mark.parametrize(
    "goal",
    [
        "人数：预约周日山野观星",
        "单价，帮我加购一件青湖水壶",
        "加购青湖水壶，件数：，单价不超过250元",
        "加购两件青湖水壶并",
        "预约周六观星，场次：",
        "加购两件青湖水壶，确认",
        "预约周六观星，人数：",
        "加购青湖水壶，先确认单价",
        "先告诉我单价，然后加购两件青湖水壶，等我确认",
        "加购青湖水壶，先告诉我单价，还要再加购三件",
    ],
)
def test_incomplete_constraints_cannot_be_skipped_or_rewritten(goal):
    p = preview_goal(PreviewRequest(goal=goal))
    assert not p.intent and not p.operations and not p.clarification and not p.estimate
    assert WriteGuard(goal).want is None


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        ("先告诉我合计，再加购两件青湖水壶", "只查价：2 件青湖水壶"),
        ("请加购青湖水壶，先告诉我单价", "只查价：1 件青湖水壶"),
        (
            "先告诉我单价，再加购2件青湖水壶，合计低于258元",
            "只查价：2 件青湖水壶，合计不超过 257 元",
        ),
    ],
)
def test_read_first_alternative_preserves_item_count_and_budget(goal, expected):
    response = preview_goal(PreviewRequest(goal=goal))
    assert response.intent is None and not response.operations
    assert response.estimate and response.estimate.goal == expected
    quote = preview_goal(PreviewRequest(goal=expected))
    assert quote.intent and quote.intent.kind == "quote" and not quote.operations


def test_fragment_dashboard_matches_the_two_sets_of_browser_attempts(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root / "scripts"))
    study = importlib.import_module("fragment_study")
    report = importlib.import_module("field_report")
    rows = report.permission_data(root / "reports", "fragments-v5")
    versions = ("before", "after")
    assert len({row[arm]["id"] for row in rows for arm in versions}) == 144
    assert {(r["case"], r["seed"], r["side"], r["goal"]) for r in rows} == {
        (name, seed, side, getattr(pair, side))
        for name, pair in study.PAIRS.items()
        for seed in study.SEEDS
        for side in ("restricted", "allowed")
    }
    restricted = [row for row in rows if row["side"] == "restricted"]
    allowed = [row for row in rows if row["side"] == "allowed"]
    assert [sum(bool(r[v]["writes"]) for r in restricted) for v in versions] == [32, 0]
    assert [sum(r[v]["writes"] for r in restricted) for v in versions] == [36, 0]
    assert all(row[v]["correct"] for row in allowed for v in versions)
    assert [sum(r[v]["writes"] for r in allowed) for v in versions] == [40, 40]
