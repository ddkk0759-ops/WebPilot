"""The published table observations must agree with the literal synthetic cells."""

import importlib
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "reports/table-v10/observations.json"


@pytest.fixture
def stage(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    audit = importlib.import_module("table_lookup_study")
    return audit, audit.Study.model_validate_json(DATA.read_bytes())


def test_results_include_ambiguous_and_absent_queries_in_both_splits(stage):
    audit, data = stage
    assert audit.verify(data) == {
        "exact": 96,
        "absent": 96,
        "missing": 240,
        "suggested": 96,
        "manual": 144,
    }
    for group, count in [(data.results[:216], 66), (data.results[216:], 30)]:
        assert Counter(x.kind for x in group) == {"exact": 48, "missing": 120, "absent": 48}
        assert sum(bool(x.followup) for x in group) == 120
        assert sum(bool(x.result.check.field_clarification) for x in group) == count
        assert all(x.result.model_calls == 0 for x in group)
        assert all(x.result.answer is None for x in group if x.kind != "exact")


def test_edited_readings_or_swapped_attempts_do_not_count(stage):
    audit, data = stage
    sample = data.results[0].result
    sample.check.field_evidence.row += 1
    with pytest.raises(ValueError, match="正确行"):
        audit.verify(data)
    sample.check.field_evidence.row -= 1
    sample.answer = "13:59"
    with pytest.raises(ValueError, match="正确行"):
        audit.verify(data)
    data.results.reverse()
    with pytest.raises(ValueError, match="顺序"):
        audit.verify(data)


def test_an_abstention_must_give_the_right_reason_and_never_carry_an_answer(stage):
    audit, data = stage
    negative = next(r for r in data.results if r.kind == "absent")
    with pytest.raises(ValidationError):
        audit.TableResult.model_validate({**negative.result.model_dump(), "answer": "19:20"})
    negative.result.check.detail = "网页打不开"
    with pytest.raises(ValueError, match="零行"):
        audit.verify(data)


def test_suggesting_another_column_or_suppressing_a_followup_fails_audit(stage):
    audit, data = stage
    record = next(r for r in data.results if r.followup)
    record.result.check.field_clarification.matches += 1
    with pytest.raises(ValueError, match="追问"):
        audit.verify(data)
    record.result.check.field_clarification = None
    record.followup = None
    with pytest.raises(ValueError, match="追问"):
        audit.verify(data)
