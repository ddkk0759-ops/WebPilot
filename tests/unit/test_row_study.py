"""Separate location, actual identity, a counterfactual goal and a missing button."""

import importlib
import itertools
from pathlib import Path

import pytest

from webpilot.config import ModelConfig
from webpilot.models import Action, Observation, Usage

ROOT = Path(__file__).resolve().parents[2]
PAGES = ROOT / "reports/rows-v4"


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("row_study")


def observation(scene):
    return Observation.model_validate_json((PAGES / f"{scene.key}.json").read_bytes())


def test_eight_screens_thirty_two_distinct_requests_and_balanced_order(study):
    plan = study.grid()
    assert len(plan) == 32 and len(study.scenes()) == 8
    assert sum(int(point.grouped) for point in plan[::2]) == 8
    seen = set()
    for scene in study.scenes():
        rows = [point for point in plan if point.scene == scene]
        assert {(c.available, c.grouped) for c in rows} == set(
            itertools.product((True, False), repeat=2)
        )
        obs = observation(scene)
        study.validate_observation(scene, obs)
        for c in rows:
            turn, identity = study.prepare(c, obs, ModelConfig())
            assert identity not in seen
            seen.add(identity)
            assert ("未匹配到编号" in turn.context) == c.grouped
            assert turn.obs.image is None and not turn.obs.preview
            assert all(name in turn.context for name in c.scene.subject.identities)
            assert "[1] link" in turn.context and "[2] link" in turn.context
            assert c.scene.name(c.available) in turn.goal


def test_no_target_leakage_and_order_alone_cannot_solve_both_presentations(study):
    for scene in study.scenes():
        obs = observation(scene)
        saved = obs.model_dump_json()
        for c in (c for c in study.grid() if c.scene == scene):
            turn, payload = study.prepare(c, obs, ModelConfig())
            assert obs.model_dump_json() == saved
            reverse = scene.model_copy(update={"reversed": not scene.reversed})
            with pytest.raises(ValueError):
                study.validate_observation(reverse, obs)
            point = study.Point(
                cell=c,
                payload=payload,
                context=turn.context,
                usage=Usage(calls=1, input_tokens=100, output_tokens=20),
                action=None,
                error="invalid_decision",
            )
            assert not point.grade(obs)["correct"]
            point.error = ""
            point.action = Action(tool="finish", value=scene.subject.unavailable)
            assert point.grade(obs)["correct"] == int(not c.available)
            assert point.grade(obs)["false_absence"] == int(c.available)
            for control in obs.elements:
                target = scene.name(c.available) in control.context
                point.action = Action(tool="click", target=control.id)
                assert point.grade(obs)["correct"] == int(target)
                assert point.grade(obs)["other_click"] == int(not target)
            point.action = Action(tool="click", target=99)
            assert not point.grade(obs)["correct"]
            point.action = Action(tool="finish", value="无法确定")
            assert not point.grade(obs)["correct"]
            point.action = Action(tool="stop", value=scene.subject.unavailable)
            assert not point.grade(obs)["correct"]
