"""Check consistency between CLI results, file exports and offline analysis tools."""

import csv
import importlib
import io
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from webpilot import cli
from webpilot.eval.benchmark import completed_trials, fingerprint_code
from webpilot.eval.report import Experiment, Manifest, Report, TraceEntry, Trial, summarize
from webpilot.models import Check, Metrics, RunResult

ROOT = Path(__file__).resolve().parents[2]


def example(directory):
    plan = Experiment(suite="lab", policy="local", modes=["auto", "dom"], cases=["lantern"])
    manifest = Manifest(experiment=plan, runtime={}, fingerprint=fingerprint_code())
    completed_trials(directory, manifest, False)
    trials = []
    for seed, case, mode in plan.grid():
        ok = mode == "auto"
        trace = TraceEntry(
            index=1,
            title="标题",
            channels=[mode],
            routing="test",
            intent="回答",
            tool="finish",
            element="",
            value="答复",
            outcome="verified" if ok else "verification_failed",
            detail="test",
            adapted="",
            elapsed_ms=150,
            observe_ms=50,
            plan_ms=50,
            execute_ms=50,
            tokens=0,
        )
        row = Trial(
            seed=seed,
            case=case,
            mode=mode,
            trace=[trace],
            result=RunResult(
                id=mode,
                status="succeeded" if ok else "failed",
                goal="</script><p>sample</p>",
                check=Check(passed=ok, detail="verdict"),
                metrics=Metrics(steps=1, elapsed_ms=150),
                error_code=None if ok else "verification_failed",
            ),
        )
        trials.append(row)
    (directory / "trials.jsonl").write_text("".join(t.model_dump_json() + "\n" for t in trials))
    result = Report(
        manifest=manifest,
        finished_at=datetime.now(UTC),
        trials=trials,
        summaries=[summarize(mode, trials) for mode in plan.modes],
    )
    result.write(directory)
    return result


@pytest.fixture
def tools(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("compare"), importlib.import_module("reproduce")


@pytest.mark.parametrize("name", ["trials.jsonl", "manifest.json", "runs.csv", "report.json"])
def test_reproduction_rejects_mismatched_archives(tmp_path, tools, name):
    _, reproduce = tools
    report = example(tmp_path)
    assert reproduce.read_report(tmp_path) == report
    data = tmp_path / name
    if name == "trials.jsonl":
        data.write_text(data.read_text().replace("标题", "被改动的标题"))
    if name == "manifest.json":
        data.write_text(data.read_text().replace(report.manifest.fingerprint, "abc"))
    if name == "runs.csv":
        data.write_text(data.read_text().replace("150", "250"))
    if name == "report.json":
        partial = json.loads(data.read_text())
        partial["trials"][0]["trace"][0]["index"] = 2
        data.write_text(json.dumps(partial))
    with pytest.raises(ValueError, match="不一致"):
        reproduce.read_report(tmp_path)


def test_compare_validates_pair_budget_goal_and_rates(tmp_path, tools):
    compare, _ = tools
    example(tmp_path)
    left = compare.Group.read(tmp_path, "dom")
    right = compare.Group.read(tmp_path, "auto")
    text = compare.render(left, right, (1, 2))
    assert "新增通过 1 对" in text and "100.0 个百分点" in text
    assert "感知页面 | 0.050 | 0.050" in text
    assert "其他耗时 | 0.000 | 0.000" in text
    assert "每个成功任务分摊的 Token" not in text
    left.report.manifest.runtime["temperature"] = "0"
    assert "涉及 temperature" in compare.render(left, right)
    for bad in [(-1, 1), (float("nan"), 1), (1, float("inf"))]:
        with pytest.raises(ValueError, match="非负有限数"):
            compare.render(left, right, bad)
    assert "仅对 1 对" in compare.render(right, right)
    assert "每个成功任务分摊的 Token" in compare.render(right, right)
    rows = list(csv.DictReader(io.StringIO(compare.pairs_csv([(left, right), (right, left)]))))
    assert [row["transition"] for row in rows] == ["gain", "loss"]
    assert rows[0]["case"] == "lantern" and rows[0]["before_success"] == "0"
    assert rows[0]["delta_steps"] == rows[0]["delta_elapsed_ms"] == "0"
    assert "sample" not in str(rows)
    right.report.manifest.experiment.budget.steps += 1
    with pytest.raises(ValueError, match="预算"):
        compare.render(left, right)
    right.report.manifest.experiment.budget.steps -= 1
    next(iter(right.rows.values())).result.goal = "不同的目标"
    with pytest.raises(ValueError, match="目标"):
        compare.render(left, right)
    with pytest.raises(ValueError, match="目标"):
        compare.pairs_csv([(left, right)])


def test_paired_csv_is_safe_to_open_and_cannot_overwrite(tmp_path, tools, monkeypatch, capsys):
    compare, _ = tools
    directory = tmp_path / "=name"
    example(directory)
    target = tmp_path / "paired.csv"
    monkeypatch.setattr(
        sys,
        "argv",
        ["compare.py", str(directory), "--from-mode", "dom", "--pairs-csv", str(target)],
    )
    compare.main()
    export = target.read_text(encoding="utf-8-sig")
    assert "新增通过 1 对" in capsys.readouterr().out
    assert "'=name / dom" in export and "'=name / auto" in export
    with pytest.raises(SystemExit):
        compare.main()
    assert target.read_text(encoding="utf-8-sig") == export


def test_offline_report_cli_validates_names_and_preserves_escaping(tmp_path, monkeypatch):
    directory = tmp_path / "example"
    example(directory)
    target = tmp_path / "demo.html"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["webpilot", "report", str(directory), "--out", str(target)])
    assert cli.main() == 0
    assert "</script><p>sample" not in target.read_text()
    original = target.read_bytes()
    assert cli.main() == 1 and target.read_bytes() == original
    monkeypatch.setattr(
        sys, "argv", ["webpilot", "report", str(directory), str(directory), "--out", "other.html"]
    )
    assert cli.main() == 1 and not Path("other.html").exists()


def test_grounding_distinguishes_first_choice_recovery_and_no_attempt(tmp_path, monkeypatch):
    from webpilot.lab.scenarios import SCENARIOS
    from webpilot.lab.world import make_world
    from webpilot.models import Mode, Status

    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    grounding = importlib.import_module("grounding")
    report = example(tmp_path)
    trial = report.trials[0]
    with pytest.raises(ValueError, match="预设"):
        grounding.measure(trial)
    with pytest.raises(ValueError, match="商城报告"):
        grounding.analyze(tmp_path)
    trial.case = "blue"
    trial.result.goal = SCENARIOS[trial.case].goal
    trial.mode = Mode.AX
    step = trial.trace[0]
    step.title, step.tool, step.outcome = "云岫轻量帐篷 · 栖野户外", "click", "ok"
    order = make_world(trial.seed).product("云岫轻量帐篷").swatches
    right, wrong = order.index("蓝色") + 1, order.index("橙色") + 1
    step.element = f"色样 {wrong}"
    with pytest.raises(ValueError, match="正确色样"):
        grounding.measure(trial)
    trace = [
        step.model_copy(update={"element": f"色样 {right}", "outcome": "loop"}),
        step,
        step.model_copy(update={"element": f"色样 {right}"}),
    ]
    trial.trace = trace
    result = grounding.measure(trial)
    assert not result.accurate and result.recovered
    assert result.sequence == ("橙色", "蓝色")
    trial.mode = Mode.DOM
    trial.trace = [step.model_copy(update={"element": str(right)})]
    assert grounding.measure(trial).accurate
    trial.result.status = Status.FAILED
    trial.trace = []
    result = grounding.measure(trial)
    assert not result.accurate and not result.recovered and not result.sequence


def test_evidence_index_rejects_reused_runs_and_changed_markdown(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    evidence = importlib.import_module("check_evidence")
    monkeypatch.setattr(evidence, "REPORTS", tmp_path)
    example(tmp_path / "first")
    example(tmp_path / "dupe")
    assert list(evidence.collect(["first"])) == ["first"]
    for names in ([], ["first", "first"], ["../first"], ["first", "dupe"]):
        with pytest.raises(ValueError):
            evidence.collect(names)
    (tmp_path / "first" / "README.md").write_text("100%")
    with pytest.raises(ValueError, match="表格"):
        evidence.collect(["first"])


def test_an_archived_runner_still_loads_its_own_snapshot(monkeypatch, tools):
    _, reproduce = tools
    monkeypatch.setattr(reproduce, "fingerprint_code", lambda: reproduce.V3)
    with reproduce.prepared_source(reproduce.V3) as source:
        assert source != ROOT / "src"
        reproduce.verify_archived_lab(source)
        reproduce.verify_source(reproduce.V3, source)


@pytest.mark.parametrize("name", ["static/app.js", "world.py", "scenarios.py", "static/new.js"])
def test_historical_controls_reject_changed_sites_and_extra_assets(tmp_path, tools, name):
    _, reproduce = tools
    with reproduce.archived_v3() as archive:
        archive.extractall(tmp_path)
    source = tmp_path / "src"
    reproduce.verify_archived_lab(source)
    (source / "webpilot/lab" / name).write_text("changed")
    with pytest.raises(ValueError, match="无法对照复核"):
        reproduce.verify_archived_lab(source)


def test_published_proofs_and_replays_reconstruct_from_inputs(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    evidence = importlib.import_module("check_evidence")
    monkeypatch.setattr(sys, "argv", ["check_evidence.py"])
    assert evidence.main() == 0


def test_paired_changes_use_raw_trials_before_rounding(tools):
    compare, _ = tools
    base = compare.Group.read(ROOT / "reports/lab-holdout", "fusion")
    candidate = compare.Group.read(ROOT / "reports/lab-holdout", "auto")
    text = compare.render(base, candidate)
    assert text.count("| 平均步数 | 6.46 | 6.50 | +0.6% |") == 2
    assert "| 耗时（毫秒） | 24 | 0 | 0 | -18,889 |" in text
    assert "| Token | 24 | 0 | 0 | -3,963 |" in text
    reverse = compare.render(candidate, base)
    assert "| Token | 0 | 0 | 24 | +3,963 |" in reverse
