"""Replay the independent answer audit. No access to a browser or model is needed."""

import importlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "reports" / "verification"


@pytest.fixture
def verifier(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("audit_answers")


@pytest.fixture
def receipts(verifier):
    return verifier.load([ARCHIVE / "reference.jsonl"])


def test_answer_and_page_are_checked_separately(verifier, receipts):
    assert len(receipts) == 24
    assert {case for case, _ in receipts} == set(verifier.SCENARIOS)
    for row in receipts.values():
        for name, (answer, expected) in verifier.controls(row).items():
            assert row.accepts(answer) == expected, (row.case, row.seed, name, answer)
        # A correct answer alone is insufficient without the independent browser evidence.
        blank = row.model_copy(update=dict(path="/", visible="", visited=[], state={}))
        assert not blank.accepts(row.reference)


def test_reference_must_match_the_recorded_goal_world_and_state(verifier, tmp_path):
    receipts = ARCHIVE / "reference.jsonl"
    row = json.loads(receipts.read_text().splitlines()[0])
    with pytest.raises(ValueError, match="重复"):
        verifier.load([receipts, receipts])
    copy = tmp_path / "invalid.jsonl"
    for field, value in [
        ("world_sha256", "0" * 64),
        ("source", "missing"),
        ("goal", "another task"),
        ("state", {}),
        ("reference", "完成了"),
        ("visible", "加载中"),
        ("case", "bogus"),
    ]:
        copy.write_text(json.dumps({**row, field: value}))
        with pytest.raises(ValueError, match="参考页面"):
            verifier.load([copy])


def test_audit_uses_only_passed_lab_answers_and_requires_matching_receipts(verifier, receipts):
    lab = ROOT / "reports" / "lab-model"
    result = verifier.audit(receipts, [lab])
    assert len(result["checked"]) == 76
    assert all(row["accepted"] for row in result["checked"])
    assert len(result["controls"]) == 53
    assert all(row["accepted"] == row["expected"] for row in result["controls"])
    with pytest.raises(ValueError, match="商城"):
        verifier.audit(receipts, [ROOT / "reports" / "miniwob-model"])
    del receipts["tracking", 27]
    with pytest.raises(ValueError, match="缺少同目标"):
        verifier.audit(receipts, [lab])


def test_quantity_decimal_and_negation(verifier, receipts):
    row = receipts["coupon", 13]
    assert row.accepts("2 件，" + row.reference)
    for text in ["只买了 0.2 件", "两件商品用券失败", "优惠券失效", "下单 -2 件"]:
        assert not row.accepts(text + "。" + row.reference)
    order = receipts["tracking", 13]
    assert order.accepts(order.reference.replace("3 月", "03 月"))
    assert not order.accepts("已退回。" + order.reference)
    booking = receipts["booking", 13]
    for text in ["周日 19：00 2 人", "周六 19:00 预约失败，改为周日 19:00，2 位"]:
        assert booking.accepts(text)
