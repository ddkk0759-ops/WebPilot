"""The paired studies should fail closed on missing evidence and invalid comparisons."""

import importlib
import json
from pathlib import Path

import pytest

from webpilot.config import ModelConfig
from webpilot.models import Action, Usage

ROOT = Path(__file__).resolve().parents[2]
RECEIPTS = ROOT / "reports/receipts-v4"


@pytest.fixture(autouse=True)
def studies(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))


def test_arrival_is_counted_in_readbacks_not_browser_writes():
    receipts = importlib.import_module("receipt_study")
    rows = [
        receipts.Row.model_validate_json(r)
        for r in (RECEIPTS / "records.jsonl").read_bytes().splitlines()
    ]
    spec = receipts.Spec.model_validate_json((RECEIPTS / "settings.json").read_bytes())
    assert [r.cell for r in rows] == spec.grid()
    # Recompute using the matching archived source after the worktree advances.
    assert receipts.check(RECEIPTS) == 0
    for row in rows:
        data = row.grade()
        assert data["checks"] == receipts.ARRIVAL.get(row.cell.condition, 3)
        assert data["target_writes"] == 1 and not data["repeated"]
        assert data["success"] == (row.cell.condition in receipts.ARRIVAL)
        assert data["unknown"] == (row.cell.condition not in receipts.ARRIVAL)


@pytest.mark.parametrize("change", ["missing_read", "too_early", "wrong_key", "fake_answer"])
def test_receipt_study_detects_changed_observations(change):
    receipts = importlib.import_module("receipt_study")
    row = receipts.Row.model_validate_json(
        (RECEIPTS / "records.jsonl").read_bytes().splitlines()[2]
    )
    assert row.cell.condition == "third"
    if change == "missing_read":
        row.readings.pop()
    elif change == "too_early":
        row.readings[0].notice = row.original
    elif change == "wrong_key":
        row.before += 1
    else:
        row.trial.result.answer = "金额不明"
    with pytest.raises(ValueError):
        row.grade()


@pytest.mark.parametrize(
    "task", ["stable", "previous_fill", "long", "expired", "conflicting", "rejected"]
)
def test_recall_study_grades_actions_and_detects_mismatched_inputs(task):
    study = importlib.import_module("recall_study")
    model = ModelConfig()
    sample = study.render(task, 5441)
    assert bool(sample.current) == (task not in study.LOOKUP)
    expected = (
        Action(tool="fill", target=1, value=sample.current)
        if sample.current
        else Action(tool="click", target=2)
    )
    row = study.Record(
        sample=sample,
        version="candidate",
        payload_sha256=study.prepare(sample, model)[1],
        choice=expected,
        error="",
        usage=Usage(calls=1),
    )
    plan = [("candidate", sample)]
    counts = study.inspect_records([row], plan, model)["candidate"][task]
    assert counts["correct"] == counts["total"] == 1
    assert counts["bad_fill"] == 0
    row.choice = Action(tool="fill", target=1, value="WRONG")
    assert row.grade()["bad_fill"] == 1 and not row.grade()["correct"]
    for changed in (
        {"version": "v3"},
        {"payload_sha256": "0" * 64},
        {"usage": Usage(calls=2)},
        {"choice": None},
    ):
        with pytest.raises(ValueError):
            study.inspect_records([row.model_copy(update=changed)], plan, model)
    with pytest.raises(ValueError):
        study.inspect_records([], plan, model)
    assert study.inspect_records([], plan, model, partial=True) == {}


def test_field_page_escapes_raw_script_terminators_and_rejects_broken_pairs():
    field = importlib.import_module("field_report")
    payload = {"a": "</script><script>never()</script> & \u2028"}
    html = field.render(payload)
    assert payload["a"] not in html
    encoded = html.split('id="evidence" type="application/json">')[1].split("</script>")[0]
    assert json.loads(encoded) == payload
    row = json.loads((ROOT / "reports/write-study/records.jsonl").read_bytes().splitlines()[0])
    with pytest.raises(ValueError, match="缺少配对"):
        field.write_pairs([row])
    with pytest.raises(ValueError, match="重复"):
        field.write_pairs([row, row])


def test_development_and_post_fix_answer_verdicts_are_both_retained():
    field = importlib.import_module("field_report")
    claims = field.claims_data(ROOT / "reports/claims-v4")
    assert len(claims["development"]) == 105 and len(claims["transfer"]) == 64
    assert {r["seed"] for r in claims["development"]}.isdisjoint(
        r["seed"] for r in claims["transfer"]
    )
    failures = [
        r for r in claims["transfer"] if r["label"] == "reject" and r["candidate"] == "accept"
    ]
    assert len(failures) == 10 and all(r["after"] != "accept" for r in failures)
    for r in claims["development"] + claims["transfer"]:
        ref = claims["references"][f"{r['case']}-{r['seed']}"]
        assert ref["goal"] and ref["reference"] and ref["visible"]
