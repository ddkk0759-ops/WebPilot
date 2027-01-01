"""Rebuild the same three candidate lists from each independently captured page."""

import importlib
import json
from pathlib import Path

import pytest

from webpilot.models import Mode

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "reports/targets"


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("target_study")


def test_same_website_and_instructions_but_different_candidate_sets(study):
    experiment = study.check(BASE)
    official = json.loads((ROOT / "reports/miniwob-optimized/report.json").read_text())
    goals = {(t["case"], t["seed"]): t["result"]["goal"] for t in official["trials"]}
    assert study.html(experiment) == (ROOT / "docs/targets.html").read_text(encoding="utf-8")
    assert len(experiment.pages) == 12
    for page in experiment.pages:
        if page.seed in (13, 27, 95):
            assert goals[page.task, page.seed] == page.goal
        views = page.project()
        assert page.reward == 1 and page.terminated
        for mode in (Mode.DOM, Mode.AUTO):
            (matched,) = page.matches(views[mode])
            assert page.clicked == matched.ref
        if page.task == "click-link":
            assert page.target in views[Mode.AX].ax
            assert page.matches(views[Mode.AX]) == []
            assert page.tags[page.clicked]["tag"] == "span"
        else:
            assert len(page.matches(views[Mode.AX])) == 1
            assert page.tags[page.clicked]["tag"] == "button"


def test_rejects_mismatched_actions_and_unsupported_comparisons(study):
    experiment = study.check(BASE)
    first = experiment.pages[0]
    first.clicked = "never-present"
    with pytest.raises(ValueError, match="动作"):
        study.validate(experiment)
    first.goal = "Submit this page."
    with pytest.raises(ValueError, match="目标"):
        study.validate(experiment)
    experiment.pages[0] = experiment.pages[1]
    with pytest.raises(ValueError, match="不完整或重复"):
        study.validate(experiment)
    experiment.core = "x" * 64
    with pytest.raises(ValueError, match="版本不一致"):
        study.validate(experiment)


def test_target_viewer_embeds_observations_as_data_only(study):
    experiment = study.check(BASE)
    marker = "</script><b>not-markup</b>"
    first = experiment.pages[0]
    first.dom["text"] += marker
    document = study.html(experiment)
    assert marker not in document
    assert r"\u003c/script>\u003cb>not-markup" in document


def test_regenerated_report_must_match_observations(tmp_path, study):
    copy = tmp_path / "new"
    experiment = study.check(BASE)
    study.save(experiment, copy)
    assert study.check(copy) == experiment
    with pytest.raises(FileExistsError):
        study.save(experiment, copy)
    (copy / "README.md").write_text("new figures")
    with pytest.raises(ValueError, match="不符"):
        study.check(copy)
