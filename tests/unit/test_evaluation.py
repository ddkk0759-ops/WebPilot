import csv
import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from webpilot.eval.benchmark import completed_trials
from webpilot.eval.gym import GymEnv, miniwob_path
from webpilot.eval.miniwob import translate
from webpilot.eval.report import Experiment, Manifest, Report, Trial, summarize
from webpilot.models import (
    Action,
    Check,
    Element,
    Metrics,
    Mode,
    Observation,
    RunResult,
    Status,
    Usage,
)


def records():
    exp = Experiment(
        suite="lab",
        policy="model",
        modes=["auto", "dom"],
        seeds=[12, 22],
        cases=["blue", "booking"],
    )
    manifest = Manifest(experiment=exp, runtime={"model": "fixture"}, fingerprint="unit")
    trials = []
    for i, (seed, case, mode) in enumerate(exp.grid()):
        ok = i < 4
        result = RunResult(
            id=str(i),
            goal="目标",
            status=Status.SUCCEEDED if ok else Status.FAILED,
            check=Check(passed=ok, independent=True, detail="核验"),
            error_code=None if ok else "step_limit",
            metrics=Metrics(
                steps=2 + i,
                actions=1 + i,
                elapsed_ms=100 * (1 + i),
                replans=int(not ok),
                usage=Usage(
                    calls=1,
                    input_tokens=10,
                    output_tokens=i,
                    cost_usd=0.1 if ok else None,
                    estimated=not ok,
                ),
            ),
        )
        trials.append(Trial(seed=seed, case=case, mode=mode, result=result, trace=[]))
    return manifest, trials


def complete(manifest, trials):
    return Report(
        manifest=manifest,
        finished_at=datetime.now(UTC),
        trials=trials,
        summaries=[summarize(mode, trials) for mode in manifest.experiment.modes],
    )


def test_paired_experiment_rotates_modes_and_rejects_ambiguous_grids():
    _, trials = records()
    assert [t.mode for t in trials] == ["auto", "dom", "dom", "auto", "dom", "auto", "auto", "dom"]
    for invalid in [
        {"cases": ["booking", "booking"]},
        {"cases": ["unknown"]},
        {"modes": []},
        {"modes": ["vision"]},
        {"seeds": [-2]},
        {"seeds": [5, 5]},
    ]:
        with pytest.raises(ValidationError):
            Experiment(suite="lab", policy="local", **invalid)
    with pytest.raises(ValueError):
        summarize(Mode.AX, trials)


def test_trial_requires_independent_positive_verdict():
    _, trials = records()
    trial = trials[0]
    assert trial.success
    trial.result.check.independent = False
    assert not trial.success
    trial.result.check = None
    assert not trial.success
    trial.result.check = Check(passed=True, detail="ok")
    trial.result.status = Status.UNVERIFIED
    assert not trial.success


def test_aggregates_include_failures_and_only_count_independent_checks():
    manifest, trials = records()
    report = complete(manifest, trials)
    auto = report.summaries[0]
    assert auto.total == 4 and auto.passed == 2 and auto.success_rate == 0.5
    assert auto.mean_steps == 5.5 and auto.success_steps == 3.5
    assert auto.mean_ms == 450 and auto.p50_ms == 400 and auto.p95_ms == 700
    assert auto.mean_tokens == 13.5 and auto.estimated
    assert auto.total_cost_usd is auto.mean_cost_usd is None
    assert auto.failures == {"step_limit": 2}
    assert auto.replans == 2


def test_report_recalculates_aggregates_and_refuses_missing_rows(tmp_path):
    manifest, trials = records()
    report = complete(manifest, trials)
    report.write(tmp_path)
    with (tmp_path / "runs.csv").open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == len(trials)
    assert rows[0]["success"] == "1" and rows[-1]["cost_usd"] == ""
    assert "2/4" in (tmp_path / "README.md").read_text()
    assert Report.model_validate_json((tmp_path / "report.json").read_text()) == report
    payload = json.loads((tmp_path / "report.json").read_text())
    payload["summaries"][0]["passed"] += 1
    with pytest.raises(ValidationError, match="汇总"):
        Report.model_validate(payload)
    with pytest.raises(ValidationError, match="不完整"):
        complete(manifest, trials[:-1])


def test_resume_only_appends_to_a_valid_prefix_of_the_same_experiment(tmp_path):
    manifest, trials = records()
    assert completed_trials(tmp_path, manifest, False) == []
    checkpoint = tmp_path / "trials.jsonl"
    checkpoint.write_text(trials[0].model_dump_json() + "\n")
    assert completed_trials(tmp_path, manifest, True) == trials[:1]
    with pytest.raises(ValueError, match="目录已有"):
        completed_trials(tmp_path, manifest, False)
    with pytest.raises(ValueError, match="变化"):
        completed_trials(tmp_path, manifest.model_copy(update={"fingerprint": "different"}), True)
    checkpoint.write_text(trials[1].model_dump_json() + "\n")
    with pytest.raises(ValueError, match="顺序"):
        completed_trials(tmp_path, manifest, True)
    (tmp_path / "manifest.json").unlink()
    with pytest.raises(ValueError, match="必须为空"):
        completed_trials(tmp_path, manifest, True)


def test_gym_worker_enforces_local_fixtures_and_typed_actions(monkeypatch, tmp_path):
    monkeypatch.setenv("MINIWOB_URL", "https://webpilot.invalid/")
    with pytest.raises(ValueError, match="file"):
        miniwob_path()
    monkeypatch.setenv("MINIWOB_URL", (tmp_path / "space here").as_uri())
    assert miniwob_path() == tmp_path / "space here"
    with pytest.raises(ValueError, match="不支持"):
        GymEnv("unknown", 42, Mode.AUTO, False)
    obs = Observation(
        title="test",
        url="miniwob://x",
        elements=[
            Element(id=1, ref="abc2", role="textbox"),
            Element(id=2, ref="123", role="checkbox", checked=True),
            Element(id=3, ref="b2", role="combobox", options=["abc", "def"]),
        ],
    )
    value = "customer's note\nsecond line"
    assert translate(Action(tool="fill", target=1, value=value), obs) == f"fill('abc2', {value!r})"
    assert translate(Action(tool="check", target=2), obs) == "noop(0)"
    assert translate(Action(tool="check", target=2, value="false"), obs) == "click('123')"
    assert (
        translate(Action(tool="select", target=3, value="abc"), obs) == "select_option('b2', 'abc')"
    )
    assert translate(Action(tool="scroll", value="down"), obs) == "scroll(0, 180)"
    with pytest.raises(ValueError):
        translate(Action(tool="select", target=3, value="other"), obs)
    obs.elements[0].ref = "invalid reference"
    with pytest.raises(ValueError):
        translate(Action(tool="click", target=1), obs)


def test_resume_preserves_a_complete_record_without_a_newline(tmp_path):
    manifest, trials = records()
    completed_trials(tmp_path, manifest, False)
    checkpoint = tmp_path / "trials.jsonl"
    row = trials[0].model_dump_json().encode()
    checkpoint.write_bytes(row)
    assert completed_trials(tmp_path, manifest, True) == trials[:1]
    assert checkpoint.read_bytes() == row + b"\n"
    assert not list(tmp_path.glob("*.bin"))


@pytest.mark.parametrize("count", [0, 1, 7])
def test_resume_preserves_and_retries_only_the_torn_final_record(tmp_path, count):
    manifest, trials = records()
    completed_trials(tmp_path, manifest, False)
    checkpoint = tmp_path / "trials.jsonl"
    prefix = b"".join(t.model_dump_json().encode() + b"\n" for t in trials[:count])
    tail = trials[count].model_dump_json().encode().split("目标".encode())[0] + b"\xe7\x9b"
    checkpoint.write_bytes(prefix + tail)
    with pytest.warns(UserWarning, match="已备份"):
        assert completed_trials(tmp_path, manifest, True) == trials[:count]
    assert checkpoint.read_bytes() == prefix
    assert [f.read_bytes() for f in tmp_path.glob("*.bin")] == [tail]


@pytest.mark.parametrize("bad", [b'{"case":\n', b"{}", b"{typo!", b"\n", b"}"])
def test_resume_refuses_corrupt_complete_rows_and_schema_errors(tmp_path, bad):
    manifest, trials = records()
    completed_trials(tmp_path, manifest, False)
    checkpoint = tmp_path / "trials.jsonl"
    content = trials[0].model_dump_json().encode() + b"\n" + bad
    checkpoint.write_bytes(content)
    with pytest.raises(ValidationError):
        completed_trials(tmp_path, manifest, True)
    assert checkpoint.read_bytes() == content
    assert not list(tmp_path.glob("*.bin"))


def test_fixture_digest_covers_task_and_shared_files(tmp_path):
    from webpilot.eval.miniwob import FIXTURE_FILES, fixture_digest

    root = tmp_path / "miniwob"
    root.mkdir()
    with pytest.raises(ValueError, match="缺少"):
        fixture_digest(root)
    for name in FIXTURE_FILES:
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(name)
    expected = fixture_digest(root)
    for name in ("choose-list.html", "../core/core.js", "../common/ui_utils.js"):
        file = root / name
        file.write_text(name + " edit")
        assert fixture_digest(root) != expected
        file.write_text(name)
    (root / "unrelated.html").write_text("unrelated")
    assert fixture_digest(root) == expected
