"""Regression checks on the independent click counter and each injected fault."""

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "reports" / "recovery"


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("recovery_study")


@pytest.fixture
def records(study):
    return [
        study.Record.model_validate_json(line)
        for line in (ARCHIVE / "runs.jsonl").read_bytes().splitlines()
    ]


def test_recorded_outcomes_and_page_clicks(study, records):
    assert len(records) == 42
    assert study.summary(records) == (ARCHIVE / "README.md").read_text(encoding="utf-8")
    assert len({r.trial.result.id for r in records}) == len(records)
    faults = {
        "twins": "stale",
        "overlay": "action_timeout",
        "early": "verification_failed",
        "repeat": "loop",
    }
    for row in records:
        assert row.ambiguous_clicks == 0
        assert row.trial.result.metrics.usage.calls == 0
        codes = [s.outcome for s in row.trial.trace]
        if row.fault in {"none", "replace"}:
            assert row.trial.success and row.link_clicks == 1
            assert row.trial.result.metrics.relocations == int(row.fault == "replace")
            assert row.trial.result.metrics.replans == 0
        elif row.fault == "persistent":
            assert "stale" in codes and not row.trial.success and row.link_clicks == 0
            if row.budget.replans:
                assert codes[-1] == "loop" and row.trial.result.metrics.replans == 2
        else:
            assert faults[row.fault] in codes
            assert row.trial.success == bool(row.budget.replans)
            assert row.link_clicks == int(row.fault in {"early", "repeat"} or row.trial.success)
    assert sum(r.disturbances for r in records if r.fault in {"twins", "persistent"}) == 15


def test_recovery_archive_detects_inconsistent_records(study, records):
    with pytest.raises(ValueError, match="组合"):
        study.validate(records[:-1])
    original = records[0]
    for key, value in [("disturbances", 1), ("source", "missing"), ("ambiguous_clicks", 5)]:
        invalid = original.model_copy(update={key: value})
        with pytest.raises(ValueError, match="不一致"):
            study.validate([invalid, *records[1:]])
    duplicate = original.model_copy(deep=True)
    duplicate.trial.result.id = records[1].trial.result.id
    with pytest.raises(ValueError, match="重复"):
        study.validate([duplicate, *records[1:]])
