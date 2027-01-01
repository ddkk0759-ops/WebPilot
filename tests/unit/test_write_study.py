"""The paired grid must not pool seeds or silently accept partial experiments."""

import csv
import hashlib
import importlib
import io
from collections import Counter
from pathlib import Path

import pytest

from webpilot.eval.report import Experiment, Manifest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("write_study")


@pytest.fixture
def protocol(study):
    exp = Experiment(
        suite="lab", policy="model", modes=("auto",), seeds=study.DEFAULT_SEEDS, cases=study.CASES
    )
    return study.Protocol(
        manifest=Manifest(experiment=exp, runtime={}, fingerprint="0" * 64),
        runner_sha256="0" * 64,
        repeats=3,
    )


def test_grid_keeps_repeats_distinct_and_alternates_pair_order(study, protocol):
    plan = protocol.grid()
    assert len(plan) == 162
    assert Counter(c.arm for c in plan[::2]) == {"control": 41, "guarded": 40}
    groups = Counter((c.seed, c.case, c.condition, c.arm) for c in plan)
    assert len(groups) == 54 and set(groups.values()) == {3}
    for a, b in zip(plan[::2], plan[1::2], strict=True):
        assert {a.arm, b.arm} == set(study.ARMS)
        assert a.model_dump(exclude={"arm"}) == b.model_dump(exclude={"arm"})


def test_resume_pins_source_settings_and_runner(study, protocol, tmp_path):
    assert study.checkpoint(tmp_path, protocol, resume=False) == 0
    with pytest.raises(ValueError, match="续跑"):
        study.checkpoint(tmp_path, protocol, resume=False)
    with pytest.raises(ValueError, match="不同"):
        study.checkpoint(
            tmp_path, protocol.model_copy(update={"runner_sha256": "f" * 64}), resume=True
        )
    path = tmp_path / "records.jsonl"
    path.write_bytes(b'{"interrup')
    assert study.checkpoint(tmp_path, protocol, resume=True) == 0
    assert path.read_bytes() == b"" and (tmp_path / "incomplete.part").read_bytes() == b'{"interrup'
    with pytest.raises(ValueError, match="缺失"):
        study.load(tmp_path)
    path.write_bytes(b"{}")
    with pytest.raises(ValueError):
        study.checkpoint(tmp_path, protocol, resume=True)
    assert path.read_bytes() == b"{}\n"


def test_original_snapshots_restore_the_exact_fingerprint(study):
    reproduce = importlib.import_module("reproduce")
    with reproduce.prepared_source(reproduce.WRITE_STUDY) as source:
        reproduce.verify_source(reproduce.WRITE_STUDY, source)
        file = source.parent / "scripts" / "write_study.py"
        assert file.is_file()
        assert hashlib.sha256(file.read_bytes()).hexdigest() == (
            "4062b38db8cb9dc110207e8280a435bd5b9db4f9592a06d1bddf257f0b130011"
        )
    assert not source.exists()


def test_repeats_costs_and_strict_vs_final_state_do_not_pool_missing_pairs(study, protocol):
    analysis = importlib.import_module("write_results")
    points = [
        analysis.Point(
            cell=cell,
            run_id=str(i),
            fault=cell.condition != "normal",
            state=True,
            answer=True,
            order=True,
            effects=True,
            ordinary=True,
            strict=True,
            extra_writes=0,
            protected=0,
            uncertain=False,
            reconciled=cell.arm == "guarded" and cell.condition == "after",
            elapsed_ms=10 + i,
            tokens=90 if cell.arm == "guarded" else 100,
            replans=0,
            steps=1,
            calls=1,
        )
        for i, cell in enumerate(protocol.grid())
    ]
    # A repeated write was later reversed, so an end-state-only test accepts it.
    points[0].strict, points[0].effects, points[0].extra_writes = False, False, 2
    # The guarded arm failed before reaching the injected fault on a different pair.
    points[2].strict, points[2].fault, points[2].ordinary = False, False, False
    s = analysis.aggregate(protocol, points)
    assert s["normal"]["control"]["repeated"] == 1
    assert s["normal"]["control"]["extra_writes"] == 2
    assert s["normal"]["control"]["end_only"] == 1
    assert s["normal"]["control"]["all_pass"] == 8
    assert s["normal"]["by_case"]["backpack"]["control"]["strict"] == 8
    assert s["before"]["guarded"]["injected"] == 26
    assert s["before"]["paired"]["joint_injections"] == 26
    assert s["after"]["guarded"]["reconciled"] == 27
    assert s["all"]["paired"]["mean_token_delta"] == -10
    assert s["all"]["paired"]["gained"] == s["all"]["paired"]["regressed"] == 1
    assert s["all"]["control"]["tokens_per_success"] == 101.25
    assert analysis.summary([points[0]])["tokens_per_success"] is None
    rows = list(csv.DictReader(io.StringIO(analysis.csv_pairs(points))))
    assert len(rows) == 81 and rows[1]["guarded_run_id"] == "2"
    with pytest.raises(ValueError, match="缺少"):
        analysis.pairs(points[:-1])
    with pytest.raises(ValueError, match="重复"):
        analysis.pairs(points + points[:1])
    with pytest.raises(ValueError, match="完整"):
        analysis.aggregate(protocol, points[::-1])
