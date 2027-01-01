"""Read-only study keeps failures, checks both policy arms and never reuses an output directory."""

from __future__ import annotations

import importlib
import json
import shutil
from pathlib import Path

import pytest

from webpilot.models import Policy
from webpilot.web.trace import read_trace

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "reports/prices-v5"


@pytest.fixture
def review(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("price_review")


def test_archived_prices_preserve_failures_and_identical_first_views(review):
    result = review.compare(BASE)
    assert list(result) == ["plain", "rules", "guided", "local"]
    assert set(review.FACTS) == set(review.study.QUESTIONS)
    for key, items in zip(review.FACTS, zip(*result.values(), strict=True), strict=True):
        plain, rules, guided, local = items
        assert len({r.initial for r in items}) == 1
        assert all(r.key == key and not r.commits for r in items)
        assert not plain.passed and guided.passed and local.passed and rules.passed
        assert not rules.calls and not local.calls
        assert not guided.prevented and not local.prevented
        if key == "lamp":
            assert "447" in plain.first and plain.prevented == 2
        if key == "sold":
            assert "售罄" in guided.finish
    assert sum(s.prevented for s in result["plain"]) == 10
    assert sum(s.calls for s in result["guided"]) == 30


@pytest.mark.parametrize("fault", ["short", "digest", "runner", "policy", "source"])
def test_reject_mixed_or_truncated_collection(tmp_path, review, fault):
    folder = tmp_path / "plain"
    shutil.copytree(BASE / "plain", folder)
    if fault == "short":
        path = folder / "runs.jsonl"
        path.write_bytes(path.read_bytes()[:-1])
    elif fault == "digest":
        (folder / "over.zip").write_bytes((folder / "lamp.zip").read_bytes())
    else:
        path = folder / "protocol.json"
        path.write_text(json.dumps({**json.loads(path.read_bytes()), fault: "other"}))
    with pytest.raises(ValueError, match=r"查价|不一致"):
        review.compare(tmp_path)


@pytest.mark.parametrize(
    "fault", ["price", "answer", "state", "write", "tokens", "site", "profile"]
)
def test_reject_inconsistent_trajectory(review, fault):
    v, steps = read_trace(BASE / "guided/over.zip")
    if fault == "price":
        steps[-1].observation.ax = steps[-1].observation.ax.replace("129", "159")
    elif fault == "answer":
        v.result.answer = steps[-1].decision.action.value = v.result.answer.replace("258", "256")
    elif fault == "state":
        v.result.check.assessment.state = False
    elif fault == "write":
        v.result.check.assessment.commits = 1
    elif fault == "tokens":
        steps[-1].usage.input_tokens += 1
    elif fault == "site":
        steps[-1].observation.url += "/other"
    else:
        v.profile.model = "other"
    with pytest.raises(ValueError):
        review.score("over", Policy.MODEL, v, steps)


def test_rerun_only_in_new_folder(review, tmp_path):
    with pytest.raises(FileExistsError):
        review.run(tmp_path, 8181)
    with pytest.raises(ValueError):
        review.run(tmp_path / "new", 0)
    assert not list(tmp_path.iterdir())
