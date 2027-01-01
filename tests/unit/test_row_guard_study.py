"""Pair the same six missing and six available targets without changing the screen."""

import importlib
from collections import Counter
from pathlib import Path

import pytest

from webpilot.agent.forms import submission_issue
from webpilot.web.trace import read_trace

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def retest(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("row_guard_study")


def test_same_start_and_real_clicks_are_attributed_to_the_correct_row(retest):
    counts = Counter()
    for case in retest.cases():
        view, steps = read_trace(retest.BASE / (case.key + ".zip"))
        s = steps[0]
        assert s.decision and s.decision.action.tool == "click"
        reason = submission_issue(view.request.goal, s.observation, s.decision.action)
        counts[case.variant, bool(reason)] += 1
        if case.variant == "absent":
            assert case.task.book.author in reason and "未收录" in reason
        else:
            assert not reason
    assert counts == {("native", False): 6, ("absent", True): 6}


def test_changed_reference_or_order_is_rejected_before_scoring(retest, tmp_path):
    spec = retest.plan(retest.fingerprint_code())
    assert len(spec.order) == len(set(spec.order)) == 12
    for change in ({"reference": "0" * 64}, {"order": spec.order[::-1]}, {"runner": "1" * 64}):
        with pytest.raises(ValueError, match="顺序"):
            retest.scores(tmp_path, spec.model_copy(update=change))
    samples = tmp_path / "samples.jsonl"
    samples.write_bytes(b"")
    with pytest.raises(ValueError, match="样本数"):
        retest.scores(tmp_path, spec)
    samples.write_bytes(b"{")
    with pytest.raises(ValueError, match="不完整"):
        retest.scores(tmp_path, spec, partial=True)


def test_switching_authors_or_changing_the_initial_page_breaks_pairing(retest, tmp_path):
    one, two = retest.cases()[:2]
    target = tmp_path / (one.key + ".zip")
    target.write_bytes((retest.BASE / (one.key + ".zip")).read_bytes())
    retest.compare_start(tmp_path, one)
    target.write_bytes((retest.BASE / (two.key + ".zip")).read_bytes())
    with pytest.raises(ValueError, match="复测的指令"):
        retest.compare_start(tmp_path, one)
