"""Integrity checks for the published MiniWoB++ table-to-form comparison."""

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def forms():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(ROOT / "scripts"))
        yield importlib.import_module("form_results"), importlib.import_module("form_replay")


@pytest.fixture(scope="module")
def cases(forms):
    results, replay = forms
    rows = results.read("dev", "labels").trials
    pages = replay.load(rows, results.ROOT / "labels-dev.jsonl")
    return {(r.seed, r.case): (r, p) for r, p in zip(rows, pages, strict=True)}


def test_all_scores_include_unsuccessful_attempts(forms):
    results, _ = forms
    dev = results.compare("dev")
    held = results.compare("holdout")
    assert set(results.SEEDS["holdout"]).isdisjoint(results.SEEDS["dev"])
    assert [results.score(r.trials) for r in dev.values()] == [
        results.Score(12, 8, 5, 43, 29, 31093),
        results.Score(12, 9, 5, 39, 0, 23349),
        results.Score(12, 12, 12, 30, 0, 18797),
    ]
    assert [results.score(r.trials) for r in held.values()] == [
        results.Score(36, 27, 14, 132, 89, 96305),
        results.Score(36, 36, 36, 90, 0, 56521),
    ]
    assert [t.seed for t in held["original"].trials if not results.won(t)] == [
        607,
        613,
        619,
        631,
        643,
        653,
        691,
        701,
        709,
    ]


def test_comparison_rejects_a_changed_manifest_goal_and_reused_run_id(forms, monkeypatch, tmp_path):
    results, _ = forms
    truth = results.read("dev", "paired")
    path = tmp_path / "paired-dev.json"
    for name in ("original", "labels"):
        file = f"{name}-dev.json"
        (tmp_path / file).write_bytes((results.ROOT / file).read_bytes())
    other_id = results.read("dev", "labels").trials[0].result.id
    monkeypatch.setattr(results, "ROOT", tmp_path)
    for changed, error in [
        ({"fingerprint": "0" * 64}, "配置"),
        ({"runtime": {**truth.manifest.runtime, "model": "other"}}, "配置"),
    ]:
        edited = truth.model_copy(update={"manifest": truth.manifest.model_copy(update=changed)})
        path.write_text(edited.model_dump_json())
        with pytest.raises(ValueError, match=error):
            results.compare("dev")
    for field, value, error in [
        ("id", other_id, "重复使用"),
        ("goal", "Different instruction", "英文目标"),
    ]:
        edited = truth.model_copy(deep=True)
        setattr(edited.trials[0].result, field, value)
        path.write_text(edited.model_dump_json())
        with pytest.raises(ValueError, match=error):
            results.compare("dev")


@pytest.mark.parametrize("field", ["step", "tokens", "image", "estimated", "reward", "seed", "end"])
def test_audits_per_step_usage_and_external_reward(forms, cases, field):
    results, _ = forms
    row = cases[42, "read-table-2"][0].model_copy(deep=True)
    last = row.trace[-1]
    usage = row.result.metrics.usage
    check = row.result.check
    if field == "step":
        last.index -= 1
    elif field == "tokens":
        last.tokens += 1
    elif field == "image":
        usage.images += 1
    elif field == "estimated":
        usage.estimated = True
    elif field == "reward":
        check.independent = False
    elif field == "seed":
        check.evidence[1] = "seed=101"
    elif field == "end":
        row.trace[0].outcome = "reward"
    with pytest.raises(ValueError):
        results.verify_trial(row)


def test_rejected_writes_cannot_be_redirected_to_a_valid_field(forms, cases):
    _, replay = forms
    row, scene = cases[202, "read-table-2"]
    assert scene.reward == 0
    assert [scene.locator(s).target for s in row.trace] == [1, 2, 3, 1, 4, 3]
    assert scene.before[2] == scene.before[3] == ["Shanon", "red"]
    assert scene.before[4] == scene.before[5] == ["Male", "red"]
    for key in ("1", "3", "0", "unknown", "[2] First name（按同排相邻标签推断）"):
        changed = row.model_copy(deep=True)
        changed.trace[4].element = key
        with pytest.raises(ValueError):
            replay.verify_scene(changed, scene)


@pytest.mark.parametrize(
    "field", ["seed", "row", "blank", "target", "source", "button", "before", "reward", "answer"]
)
def test_scene_checks_match_the_page_state_and_the_submission(forms, cases, field):
    _, replay = forms
    row, source = cases[42, "read-table-2"]
    scene = source.model_copy(deep=True)
    if field == "seed":
        scene.seed += 1
    elif field == "row":
        scene.rows[-1] = scene.rows[0]
    elif field == "blank":
        scene.rows[-1] = ("Last name", " ")
    elif field == "target":
        scene.targets[0].label = scene.targets[1].label
    elif field == "source":
        scene.targets[0].source = "Language"
    elif field == "button":
        scene.button = 1
    elif field == "before":
        scene.before[0][0] = "Female"
    elif field == "reward":
        scene.reward = 0
    else:
        scene.rows[0] = ("Language", "German")
    with pytest.raises(ValueError):
        replay.verify_scene(row, scene)


def test_partial_replay_accepts_only_a_verified_prefix(forms, tmp_path):
    results, replay = forms
    path = tmp_path / "progress.jsonl"
    rows = results.read("dev", "paired").trials
    lines = (results.ROOT / "paired-dev.jsonl").read_bytes().splitlines(keepends=True)
    path.write_bytes(lines[0])
    assert len(replay.load(rows, path, partial=True)) == 1
    with pytest.raises(ValueError, match="条数"):
        replay.load(rows, path)
    for bad in [lines[1], lines[0] + lines[0], lines[0][:-5]]:
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            replay.load(rows, path, partial=True)
