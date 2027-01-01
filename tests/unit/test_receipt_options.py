"""A model cannot opt into local answers or mark its own finish action as free."""

import importlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from webpilot import cli
from webpilot.agent.model import parse_move
from webpilot.agent.planner import PlannerError
from webpilot.eval.report import Experiment
from webpilot.models import Metrics, RunRequest

ROOT = Path(__file__).resolve().parents[2]


def test_default_requests_and_metrics_do_not_change_archived_formats():
    request = RunRequest(scenario="tracking")
    assert not request.finish_from_receipt and "finish_from_receipt" not in request.model_dump()
    assert "receipt_answers" not in Metrics().model_dump()
    assert "finish_from_receipt" not in Experiment(suite="lab", policy="model").model_dump()
    assert not cli.parser().parse_args(["run", "--case", "tracking"]).finish_from_receipt
    assert cli.parser().parse_args(["bench", "--finish-from-receipt"]).finish_from_receipt


@pytest.mark.parametrize(
    "kwargs",
    [
        {"scenario": "booking"},
        {"scenario": "miniwob-click-test", "policy": "model"},
        {"scenario": "tracking", "policy": "model", "mode": "dom"},
        {"scenario": "tracking", "policy": "model", "mode": "ax"},
        {"scenario": "tracking", "policy": "model", "mode": "fusion"},
        {"scenario": "tracking", "policy": "model", "mode": "vision"},
        {"goal": "查物流", "policy": "model", "start_url": "https://example.org"},
    ],
)
def test_only_simulated_model_auto_supports_local_answers(kwargs):
    with pytest.raises(ValidationError, match="内置商城"):
        RunRequest(finish_from_receipt=True, **kwargs)


@pytest.mark.parametrize(
    "options",
    [
        {"suite": "miniwob", "policy": "model", "modes": ("auto",)},
        {"suite": "lab", "policy": "local", "modes": ("auto",)},
        {"suite": "lab", "policy": "model", "modes": ("auto", "dom")},
    ],
)
def test_treatment_comparisons_use_one_mode_only(options):
    with pytest.raises(ValidationError, match="回执整理"):
        Experiment(finish_from_receipt=True, **options)


def test_model_cannot_label_a_generated_finish_as_a_local_receipt():
    move = {"intent": "完成", "tool": "finish", "value": "派送中"}
    assert not parse_move(json.dumps(move)).receipt_answer
    with pytest.raises(PlannerError):
        parse_move(json.dumps({**move, "receipt_answer": True}))


def test_paired_usage_and_cli_reproduction_flags_match_each_arm(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    check = importlib.import_module("check_receipts")
    reproduce = importlib.import_module("reproduce")
    source = ROOT / "reports"
    control = reproduce.read_report(source / check.OFF)
    for name in (check.OFF, check.ON):
        report = reproduce.read_report(source / name)
        argv = reproduce.replay_args(report.manifest, tmp_path / name, False)
        assert ("--finish-from-receipt" in argv) == (name == check.ON)
    treatment = reproduce.read_report(source / check.ON)
    pairs = check.match(control, treatment)
    assert len(pairs) == 24
    for key, content in check.build(source).items():
        assert content == (ROOT / "docs" / key).read_bytes()
    altered = treatment.model_copy(deep=True)
    altered.trials[0].result.id = control.trials[0].result.id
    with pytest.raises(ValueError, match="重复"):
        check.match(control, altered)
    altered = treatment.model_copy(deep=True)
    altered.manifest.runtime["model"] = "other"
    with pytest.raises(ValueError, match="不一致"):
        check.match(control, altered)
    changed = next(p for p in pairs if p.group == "仅替换末步")
    changed.enabled.trace[0].element = "其他入口"
    assert changed.group == "前序也有变化"
