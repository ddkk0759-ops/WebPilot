from __future__ import annotations

import importlib
import json
from collections import Counter
from itertools import pairwise
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("decision_study")


def test_conditions_rotate_at_each_task_and_both_directions(study):
    grid = study.grid()
    assert len(grid) == 48
    assert set(study.CASES) == {"backpack", "color", "tracking"}
    assert all(study.experiment(arm).cases == study.CASES for arm in study.ARMS)
    for task in study.CASES:
        samples = [c for c in grid if c.case == task]
        positions = Counter((c.arm, c.position) for c in samples)
        assert len(positions) == 16 and set(positions.values()) == {1}
        prior = Counter()
        for seed in study.SEEDS:
            arms = [c.arm for c in samples if c.seed == seed]
            assert sorted(arms) == list(study.ARMS)
            prior.update(pairwise(arms))
        assert len(prior) == 12 and set(prior.values()) == {1}


def test_prompt_and_budget_changes_prevent_resumption(study):
    manifests = {
        a: study.metadata(study.experiment(a), study.settings(a, 8181), "test") for a in study.ARMS
    }
    plan = study.Plan(
        source=study.fingerprint_code(),
        runner=study.digest(),
        prompt=study.prompt_digest(),
        arms=manifests,
    )
    plan.verify()
    for field in ("source", "runner", "prompt"):
        with pytest.raises(ValueError):
            plan.model_copy(update={field: "0" * 64}).verify()
    for field in ("model", "response_format", "temperature", "backend", "chromium"):
        copy = plan.model_copy(deep=True)
        copy.arms["D"].runtime[field] = "altered"
        with pytest.raises(ValueError):
            copy.verify()
    copy = plan.model_copy(deep=True)
    copy.arms["C"].experiment.budget.steps += 1
    with pytest.raises(ValueError):
        copy.verify()


def test_valid_success_can_still_include_invalid_decisions(study):
    rows = []
    file = ROOT / "reports/lab-v4-auto/trials.jsonl"
    for raw in file.read_bytes().splitlines():
        t = study.Trial.model_validate_json(raw)
        point = study.Point(cell=study.Cell(seed=t.seed, case=t.case, arm="A", position=1), trial=t)
        rows.append(point.score())
    summary = study.describe(rows)
    assert summary["passed"] == 40 and summary["invalid"] == 4 and summary["replans"] == 9
    same = study.contrast(rows, rows)
    assert same["both"] == 40 and same["median_delta_ms"] == same["delta_tokens"] == 0
    with pytest.raises(ValueError, match="相同任务"):
        study.contrast(rows, rows[::-1])
    point.trial.trace[0].tokens += 1
    with pytest.raises(ValueError):
        point.score()


def test_interrupted_report_keeps_the_unpaired_tail_out_of_all_contrasts(study, tmp_path):
    checkpoint = importlib.import_module("decision_checkpoint")
    report = importlib.import_module("field_report")
    folder = ROOT / "reports/decision-v4"
    (tmp_path / "protocol.json").write_bytes((folder / "protocol.json").read_bytes())
    journal = tmp_path / "records.jsonl"
    original = b"".join((folder / journal.name).read_bytes().splitlines(keepends=True)[:13])
    journal.write_bytes(original)
    checkpoint.verify(tmp_path, create=True)
    assert journal.read_bytes() == original
    assert not (tmp_path / "summary.json").exists()
    result = report.decision_data(tmp_path)
    assert result["recorded"] == 13 and result["planned"] == 48
    assert result["paired"] == len(result["runs"]) == 12
    assert {row["seed"] for row in result["runs"]} == {study.SEEDS[0]}
    assert all(r["tasks"] == 3 for r in result["arms"].values())
    for r in result["pairs"].values():
        assert r["gained"] + r["lost"] + r["both"] + r["neither"] == 3
    journal.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="逐次记录与汇总"):
        report.decision_data(tmp_path)
    journal.write_bytes(original)
    stage = tmp_path / "checkpoint.json"
    stage.write_text(json.dumps(json.loads(stage.read_text()) | {"paired": 8}))
    with pytest.raises(ValueError, match="所有已配齐"):
        report.decision_data(tmp_path)
    (tmp_path / "summary.json").touch()
    with pytest.raises(ValueError, match="分目录"):
        report.decision_data(tmp_path)
