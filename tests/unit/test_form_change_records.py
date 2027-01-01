"""Recompute the paired changes and reject edits to the local fixture's event log."""

import importlib
import json
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def study():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
        yield importlib.import_module("check_form_changes")


@pytest.mark.parametrize("version,old", [("original", 46), ("refresh", 0), ("bounded", 0)])
def test_single_dispatch_counts_both_unwanted_effects_and_false_rejections(study, version, old):
    rows = study.actions(version)
    assert len(rows) == 76
    assert sum(bool(r["events"]) for r in rows if r["reobserve"]) == old
    assert sum(bool(r["events"]) for r in rows if not r["reobserve"]) == 30
    box = next(r for r in rows if (r["route"], r["change"]) == ("check", "autofill"))
    assert box["current"]["values"] == ["true"]
    assert box["events"] == ([["input", "false"]] if old else [])


@pytest.mark.parametrize(
    "version,passed,bad,calls,tokens",
    [("original", 6, 5, 16, 9200), ("refresh", 11, 4, 45, 39373), ("bounded", 11, 0, 27, 16788)],
)
def test_recovery_and_abstention_are_separate(study, version, passed, bad, calls, tokens):
    for actor in ("model", "local"):
        rows = study.followups(version, actor)
        uncertain = [r for r in rows if r.change in study.follow.INCOMPLETE]
        assert len(rows) == 16 and len(uncertain) == 5
        assert not any(r.passed for r in uncertain)
        assert sum(r.passed for r in rows) == passed
        assert sum(r.submitted for r in uncertain) == (
            bad if actor == "model" or version == "original" else 0
        )
        assert sum(r.calls for r in rows) == (calls if actor == "model" else 0)
        assert sum(r.tokens for r in rows) == (tokens if actor == "model" else 0)


@pytest.mark.parametrize(
    "change", ["events", "target", "source", "reward", "calls", "steps", "scope"]
)
def test_independent_page_events_have_to_match_the_recorded_actions(study, change):
    lines = (study.ROOT / "bounded-model.jsonl").read_bytes().splitlines()
    row = next(r for r in map(json.loads, lines[1:]) if r["change"] == "source")
    if change == "events":
        row["events"][1][2] = "P8"
    elif change == "target":
        row["trace"][1]["element"] = "[1] Seat（按同排相邻标签推断）"
    elif change == "source":
        row["snapshots"][1]["rows"][0][1] = "P8"
    elif change == "reward":
        row["result"]["check"]["independent"] = False
    elif change == "calls":
        row["trace"][0]["usage"]["calls"] = 0
    elif change == "steps":
        row["trace"].pop(0)
    else:
        row["changed_at"] = 2
    with pytest.raises(ValueError):
        study.audit(row, "source", True)
