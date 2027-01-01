"""Navigation fixtures are opt-in and do not change the earlier benchmark digests."""

import pytest

from webpilot.cli import parser
from webpilot.eval.gym import GymEnv
from webpilot.eval.miniwob import (
    BENCH_TASKS,
    CATALOG_SHA256,
    CORE_TASKS,
    FIXTURE_SHA256,
    PANEL_FILES,
    PANEL_TASKS,
    PANELS_SHA256,
    TASKS,
    expected_digest,
    fixture_digest,
)
from webpilot.eval.report import Experiment
from webpilot.models import Mode, Policy


def test_new_navigation_tasks_only_run_by_choice():
    assert Experiment(suite="miniwob", policy=Policy.MODEL).cases == TASKS
    selected = Experiment(
        suite="miniwob", policy=Policy.MODEL, cases=PANEL_TASKS, modes=(Mode.AUTO,)
    )
    assert len(selected.grid()) == 4
    for name in PANEL_TASKS:
        flags = parser().parse_args(["gym", "--case", name])
        assert GymEnv(flags.case, 42, Mode.AUTO, False).task == name
        assert expected_digest((name,)) == PANELS_SHA256
    assert expected_digest(BENCH_TASKS) == PANELS_SHA256
    assert expected_digest(TASKS) == CATALOG_SHA256
    assert expected_digest(CORE_TASKS) == FIXTURE_SHA256
    with pytest.raises(ValueError):
        GymEnv("../click-tab-2", 42, Mode.AUTO, False)


def test_aliases_and_auxiliary_assets_are_included_in_navigation_digest(tmp_path):
    root = tmp_path / "miniwob"
    for filename in PANEL_FILES:
        path = root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(filename)
    initial = fixture_digest(root, PANEL_TASKS)
    old = fixture_digest(root, TASKS)
    for filename in ("click-tab-2.html", "../core/jquery-ui-hacks.js", PANEL_FILES[-1]):
        path = root / filename
        path.write_text("changed")
        assert fixture_digest(root, BENCH_TASKS) != initial
        assert fixture_digest(root, TASKS) == old
        path.write_text(filename)
