"""Cross-check recorded model calls, the rendered row and the independent result."""

import importlib
from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    return importlib.import_module("multikey_review")


def test_whole_page_and_per_question_totals_use_the_same_attempts(audit):
    assert (audit.ROOT / "results.json").read_text("utf-8") == audit.results()
    for split in ("development", "holdout"):
        result = audit.review(split)
        for key in ("original", "paired"):
            record = result[key]
            assert record["tasks"] == 48 == sum(record["first"].values())
            assert record["tokens"] == record["input_tokens"] + record["output_tokens"]
            assert record["passed"] == sum(record["by_filter_count"].values())
            assert record["passed"] == sum(len(p["passed"]) for p in record["pages"])
            assert record["complete_pages"] == sum(len(p["passed"]) == 4 for p in record["pages"])
            assert len(record["pages"]) == len({p["id"] for p in record["pages"]}) == 12
            costs = result["cost_by_original_outcome"]
            assert record["tokens"] == sum(group[key] for group in costs.values())
        assert result["gained"] - result["lost"] == (
            result["paired"]["passed"] - result["original"]["passed"]
        )


def test_traces_cannot_change_query_order_or_replace_a_cell_in_a_hint(audit):
    old = audit.load("development", "original")
    paired = audit.load("development", "paired")
    q = audit.lookups("development")[4]
    first = old.inputs.items[4].context
    second = paired.inputs.items[4].context
    assert audit.check_hint(q, first, second)
    altered = second.removeprefix(first).replace(q.answer, q.neighbor)
    with pytest.raises(ValueError, match="完整行"):
        audit.check_hint(q, first, first + altered)
    with pytest.raises(ValueError, match="完整行"):
        audit.check_hint(q, first, second.removeprefix(first))
    paired.inputs.items[4].context = first + altered
    with pytest.raises(ValueError, match="摘要"):
        audit.compare("development", old, paired)
    old.results[0], old.results[1] = old.results[1], old.results[0]
    with pytest.raises(ValueError, match="摘要"):
        old.inputs.compare(old.spec, old.results)


def test_field_position_must_match_the_record_even_if_answer_is_correct(audit):
    study = importlib.import_module("multikey_study")
    q = audit.lookups("development")[0]
    trace = audit.load("development", "paired").results[0]
    trace.moves[-1].position = (1, 2, 1)
    with pytest.raises(ValueError, match="核验位置"):
        study.audit(q, trace)
