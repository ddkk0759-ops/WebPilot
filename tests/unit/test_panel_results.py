"""Keep rejected proposals separate from confirmed BrowserGym clicks."""

import importlib
import json
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def panels():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
        yield importlib.import_module("panel_results")


def test_published_development_scores_include_failed_decisions(panels):
    reports = panels.compare("dev")
    assert panels.score(reports["original"].trials) == panels.Score(12, 6, 56, 7, 38019, 45, 19, 9)
    assert panels.score(reports["state"].trials) == panels.Score(12, 8, 49, 6, 33321, 34, 4, 1)
    assert panels.score(reports["guided"].trials) == panels.Score(12, 12, 27, 0, 12271, 27, 0, 0)
    first = reports["original"].trials[0]
    assert [s.element for s in first.trace].count("Tab #2") == 3
    assert panels.heading_clicks(first) == ["Tab #2", "Tab #2"]


@pytest.mark.parametrize(
    "reason", ["goal", "trace", "calls", "seed", "reward", "outcome", "status"]
)
def test_reward_must_belong_to_the_same_trial_and_match_its_outcome(panels, reason):
    trial = panels.read("dev", "original").trials[0]
    if reason == "goal":
        trial.result.goal = ""
    elif reason == "trace":
        trial.trace[1].index = 1
    elif reason == "calls":
        trial.result.metrics.usage.calls -= 1
    elif reason == "seed":
        trial.result.check.evidence[1] = "seed=54321"
    elif reason == "reward":
        trial.result.check.evidence[-1] = "reward=0"
    elif reason == "outcome":
        trial.trace[-1].outcome = "ok"
    else:
        trial.result.status = panels.Status.FAILED
    with pytest.raises(ValueError):
        panels.verify_trial(trial)


@pytest.mark.parametrize(
    "reason", ["wrong_model", "order", "reused", "goal", "revision", "summary"]
)
def test_cross_version_identity_and_configuration(panels, tmp_path, monkeypatch, reason):
    originals = json.loads((panels.ROOT / "original-dev.json").read_bytes())
    for version in ("original", "state", "guided"):
        path = f"{version}-dev.json"
        data = json.loads((panels.ROOT / path).read_bytes())
        if version == "guided":
            if reason == "wrong_model":
                data["manifest"]["runtime"]["model"] = "different"
            elif reason == "order":
                data["trials"].reverse()
            elif reason == "reused":
                data["trials"][0]["result"]["id"] = originals["trials"][0]["result"]["id"]
            elif reason == "goal":
                data["trials"][0]["result"]["goal"] = "Something else"
            elif reason == "revision":
                data["manifest"]["fingerprint"] = "0" * 64
            else:
                data["summaries"].clear()
        (tmp_path / path).write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(panels, "ROOT", tmp_path)
    with pytest.raises(ValueError):
        panels.compare("dev")


def test_new_variants_preserve_losses_and_one_repeated_title(panels):
    data = panels.compare("holdout")
    old, new = data["original"].trials, data["guided"].trials
    assert panels.score(old) == panels.Score(24, 9, 124, 17, 86342, 75, 33, 22)
    assert panels.score(new) == panels.Score(24, 24, 67, 0, 30811, 67, 1, 0)
    pairs = list(zip(old, new, strict=True))
    assert sum(not panels.won(a) and panels.won(b) for a, b in pairs) == 15
    assert [
        a.seed for a, b in pairs if b.result.metrics.usage.tokens > a.result.metrics.usage.tokens
    ] == [7123, 7127, 7207]
    assert panels.heading_clicks(
        next(r for r in new if r.case.endswith("-hard") and r.seed == 7187)
    ) == ["2", "2", "3"]


@pytest.fixture(scope="module")
def recheck():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
        yield importlib.import_module("panel_replay")


@pytest.mark.parametrize(("split", "count", "steps"), [("dev", 36, 132), ("holdout", 48, 191)])
def test_records_keep_every_step_including_empty_and_blocked_states(
    panels, recheck, split, count, steps
):
    rows = [r for report in panels.compare(split).values() for r in report.trials]
    scenes = recheck.load(rows, panels.ROOT / f"views-{split}.jsonl")
    assert len(scenes) == count
    assert sum(len(r.before) for r in scenes) == steps
    assert any(v.opened and not v.links for r in scenes for v in r.before)
    assert any(r.reward is None for r in scenes)
    for row, scene in zip(rows, scenes, strict=True):
        for i, step in enumerate(row.trace[:-1]):
            if step.outcome in {"invalid_decision", "loop", "gym_action"}:
                assert scene.before[i] == scene.before[i + 1]


@pytest.mark.parametrize("change", ["heading", "opened", "links", "target", "reward", "unknown"])
def test_changed_control_or_replay_does_not_silently_change_the_story(panels, recheck, change):
    rows = panels.read("dev", "original").trials
    original = rows[0]
    view = recheck.Record.model_validate_json(
        (panels.ROOT / "views-dev.jsonl").read_bytes().splitlines()[0]
    )
    if change == "heading":
        view.headings.reverse()
    elif change == "opened":
        view.before[1].opened = None
    elif change == "links":
        view.before[2].links.reverse()
    elif change == "target":
        original.trace[-1].element = "missing"
    elif change == "reward":
        view.reward = 0
    else:
        original.trace[1].tool = "fill"
    with pytest.raises(ValueError):
        recheck.verify(original, view)


@pytest.mark.parametrize("split", ["dev", "holdout"])
def test_rules_are_independent_and_use_no_model_calls(panels, split):
    results = panels.compare(split)
    supplement = panels.rules(split, results)
    assert supplement.manifest.experiment.policy == panels.Policy.LOCAL
    assert all(r.result.metrics.usage == panels.Usage() for r in supplement.trials)
    assert all(not step.tokens for row in supplement.trials for step in row.trace)
    assert [trial.seed for trial in supplement.trials if not panels.won(trial)] == (
        [217, 217] if split == "dev" else [7187]
    )
    trial = supplement.trials[0]
    trial.result.metrics.usage.calls = 1
    with pytest.raises(ValueError, match="本地规则"):
        panels.verify_trial(trial, local=True)
