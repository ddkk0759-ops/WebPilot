"""Round trips use the actual archived browser observations, including MiniWoB++."""

import base64
import importlib
import json
import sys
import zipfile
from pathlib import Path

import pytest

from webpilot import cli
from webpilot.models import RunRequest, Status
from webpilot.storage import Journal
from webpilot.web.replay import offline_html, zip_trace
from webpilot.web.trace import read_trace

ROOT = Path(__file__).resolve().parents[2]


def load_demo(monkeypatch, name):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    tour = importlib.import_module("build_tour")
    view, steps = tour.recording(ROOT / f"docs/demos/{name}.html")
    for step in steps:
        step.observation.preview = base64.b64decode(step.frame.partition(",")[2], validate=True)
    return view, steps


@pytest.mark.parametrize("name", ["color", "booking", "coupon", "recovery", "miniwob"])
def test_observations_roundtrip_without_a_journal(tmp_path, monkeypatch, name):
    view, steps = load_demo(monkeypatch, name)
    source = tmp_path / "archived.zip"
    source.write_bytes(zip_trace(view, steps))
    loaded, history = read_trace(source)
    assert loaded == view
    assert len(history) == view.metrics.steps
    assert offline_html(loaded, history) == offline_html(view, steps)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["archived.zip"]


def test_cli_restores_steps_without_frames_or_any_project_configuration(
    monkeypatch, tmp_path, capsys
):
    view, steps = load_demo(monkeypatch, "coupon")
    view.request.record = False
    for step in steps:
        step.observation.preview = None
    source = tmp_path / "trace.zip"
    target = tmp_path / "output/index.html"
    source.write_bytes(zip_trace(view, steps))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WEBPILOT_MODEL_TIMEOUT", "not-a-valid-setting")
    monkeypatch.setattr(sys, "argv", ["webpilot", "replay", str(source)])
    assert cli.main() == 0
    assert "0 张截图" in capsys.readouterr().out
    assert not target.exists()
    monkeypatch.setattr(sys, "argv", ["webpilot", "replay", str(source), "--out", str(target)])
    assert cli.main() == 0
    assert target.read_bytes() == offline_html(view, steps)
    target.write_text("keep existing")
    assert cli.main() != 0
    assert target.read_text() == "keep existing"
    summary = tmp_path / "share/summary.html"
    monkeypatch.setattr(sys, "argv", ["webpilot", "replay", str(source), "--summary", str(summary)])
    assert cli.main() == 0
    assert "统计摘要" in summary.read_text() and view.request.goal not in summary.read_text()
    assert cli.main() != 0
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--out", str(target)])
    with pytest.raises(SystemExit):
        cli.main()
    assert not (tmp_path / ".webpilot").exists()


def test_run_cancelled_before_observation_can_still_be_opened(tmp_path):
    journal = Journal(tmp_path / "state")
    request = RunRequest(goal="查看商品")
    blank = journal.create(request)
    ended = journal.abort(blank.id)
    source = tmp_path / "cancel.zip"
    source.write_bytes(zip_trace(ended, []))
    view, steps = read_trace(source)
    assert view.status == Status.CANCELLED and not steps


@pytest.fixture
def members(tmp_path, monkeypatch):
    view, steps = load_demo(monkeypatch, "color")
    source = tmp_path / "source.zip"
    source.write_bytes(zip_trace(view, steps))
    with zipfile.ZipFile(source) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist()}


def create(source, rows):
    with zipfile.ZipFile(source, "x", compression=zipfile.ZIP_DEFLATED) as output:
        for key, value in rows.items():
            output.writestr(key, value)
    return source


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("missing", "缺少"),
        ("frame", "不匹配"),
        ("extra", "非预期"),
        ("orphan", "未关联"),
        ("broken_image", "损坏"),
        ("missing_ref", "缺少截图"),
        ("out_of_order", "不连续"),
        ("wrong_id", "最终状态"),
        ("wrong_count", "汇总"),
        ("invalid_step", "JSON"),
        ("usage", "用量"),
        ("unverified", "独立验收"),
        ("dimensions", "尺寸"),
    ],
)
def test_refuses_inconsistent_export(tmp_path, members, change, reason):
    meta = json.loads(members["run.json"])
    rows = [json.loads(s) for s in members["trace.jsonl"].splitlines()]
    first = rows[0]["frame"]
    if change == "frame":
        del members[first]
    if change == "extra":
        members["notes.txt"] = b"not part of a trace"
    if change == "orphan":
        members["frames/100.jpg"] = members[first]
    if change == "broken_image":
        members[first] = b"incomplete"
    if change == "missing_ref":
        rows[0]["frame"] = None
    if change == "out_of_order":
        rows.reverse()
    if change == "wrong_id":
        meta["result"]["id"] = "a" * 32
    if change == "wrong_count":
        rows.pop()
    if change == "invalid_step":
        rows[0]["unexpected"] = "should not be parsed"
    if change == "usage":
        rows[0]["usage"]["calls"] += 2
    if change == "unverified":
        rows[-1]["check"] = None
    if change == "dimensions":
        rows[0]["observation"]["height"] -= 1
    members["run.json"] = json.dumps(meta)
    members["trace.jsonl"] = "\n".join(json.dumps(r) for r in rows)
    if change == "missing":
        del members["run.json"]
    if change == "wrong_count":
        del members["frames/006.jpg"]
    with pytest.raises(ValueError, match=reason):
        read_trace(create(tmp_path / "modified.zip", members))


def test_rejects_duplicate_names_oversize_and_non_archives(tmp_path, members, monkeypatch):
    from webpilot.web import trace

    unknown = tmp_path / "empty"
    with pytest.raises(ValueError, match="指定"):
        read_trace(unknown)
    unknown.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="完整"):
        read_trace(unknown)
    duplicate = create(tmp_path / "copy.zip", members)
    with zipfile.ZipFile(duplicate, "a") as duplicate_bundle, pytest.warns(UserWarning):
        duplicate_bundle.writestr("run.json", members["run.json"])
    with pytest.raises(ValueError, match="重复"):
        read_trace(duplicate)
    monkeypatch.setattr(trace, "LIMIT", 5)
    with pytest.raises(ValueError, match="超过"):
        read_trace(duplicate)


def test_shipped_zip_and_the_ax_contrast_share_the_real_miniwob_page(monkeypatch):
    """The two sessions expose different candidate lists for the same pixels."""
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    tour = importlib.import_module("build_tour")
    source = ROOT / "docs/examples/click-link.zip"
    view, steps = read_trace(source)
    assert offline_html(view, steps) == source.with_suffix(".html").read_bytes()
    other, failed = tour.recording(ROOT / "docs/demos/ax-link.html", allow_failure=True)
    assert view.request.goal == other.request.goal == 'Click on the link "sed".'
    assert view.request.seed == other.request.seed == 13
    assert view.profile == other.profile
    assert view.request.mode == "auto" and other.request.mode == "ax"
    assert view.status == Status.SUCCEEDED and other.status == Status.FAILED
    assert len(steps) == 1 and not failed[0].observation.elements
    assert steps[0].observation.preview == base64.b64decode(failed[0].frame.partition(",")[2])
    assert steps[0].decision.action.target == 6
    assert steps[0].observation.element(6).name == "sed"
    assert view.result.check.evidence[-1] == "reward=1"


@pytest.mark.parametrize("previous", [True, False])
def test_memory_citations_cannot_reference_a_future_or_mismatched_step(
    tmp_path, monkeypatch, previous
):
    from webpilot.models import FactSource

    view, steps = load_demo(monkeypatch, "coupon")
    source = tmp_path / "broken-citation.zip"
    query = steps[-1]
    query.context.sources = [
        FactSource(step=1 if previous else query.index, quote="从页面摘录的事实")
    ]
    source.write_bytes(zip_trace(view, steps))
    with pytest.raises(ValueError, match=r"摘录|原文"):
        read_trace(source)


def test_internal_replay_cannot_claim_external_field_proof(tmp_path, monkeypatch):
    from webpilot.models import FieldEvidence

    view, steps = load_demo(monkeypatch, "color")
    proof = FieldEvidence(name="物流状态", source="pair", block=1, row=1, column=2)
    view.result.check.field_evidence = proof
    steps[-1].check.field_evidence = proof
    source = tmp_path / "foreign-field.zip"
    source.write_bytes(zip_trace(view, steps))
    with pytest.raises(ValueError, match="字段位置"):
        read_trace(source)
