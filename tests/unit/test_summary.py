"""The shareable document must never contain a serialized run or input text."""

from contextlib import contextmanager
from pathlib import Path

import pytest

from webpilot.models import Metrics, Outcome, RunRequest, Status, Step, WriteReview
from webpilot.storage import Conflict, Journal
from webpilot.web.replay import export
from webpilot.web.summary import summary_html
from webpilot.web.trace import read_trace

EXAMPLES = Path(__file__).resolve().parents[2] / "docs/examples"


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        ("status-v5", "本机整理"),
        ("confirm-v5", "提交被拒绝"),
        ("interrupted-v4", "提交待核对"),
        ("stop-v4", "条件不满足，已停止"),
        ("click-link", "按评测环境返回的奖励判定"),
    ],
)
def test_summary_uses_counts_and_fixed_vocabulary_only(stem, expected):
    view, steps = read_trace(EXAMPLES / (stem + ".zip"))
    before = summary_html(view, steps)
    html = before.decode()
    assert expected in html and html.count('scope="row"') == view.metrics.steps
    assert "default-src 'none'" in html
    assert all(
        text not in html
        for text in (
            view.id,
            view.request.goal,
            view.created_at.isoformat(),
            "<script",
            "<img",
            "base64,",
            "https://",
            "http://",
            "data:",
            "url(",
        )
    )
    # Vary free text, recorded images and IDs simultaneously. Equality also rules
    # out escaping, encoding or hashing any of these private inputs into the file.
    sentinel = 'QY-1001 ☂ 381745 <script src="/private"></script>'
    view.request.goal = view.request.start_url = view.request.expect_answer = sentinel
    view.request.seed = 29087711
    view.result.reason = view.result.answer = view.result.goal = view.result.error_code = sentinel
    view.id = view.result.id = "9" * 32
    if view.profile:
        view.profile.model = view.profile.version = sentinel
    for step in steps:
        step.frame = sentinel
        obs = step.observation
        obs.url = obs.title = obs.text = obs.ax = obs.rationale = obs.fingerprint = sentinel
        obs.preview = obs.image = sentinel.encode()
        for element in obs.elements:
            element.name = element.value = sentinel
            element.text = element.context = element.href = sentinel
        for tab in obs.tabs:
            tab.title = sentinel
        for label in obs.unnumbered:
            label.name = label.row = sentinel
        if step.decision:
            step.decision.action.value = step.decision.intent = step.decision.note = sentinel
            step.decision.adaptation = sentinel
            step.decision.plan = [sentinel]
        if step.context:
            step.context.text = sentinel
            for source in step.context.sources:
                source.quote = sentinel
        step.outcome.detail = sentinel
        if effect := step.outcome.effect:
            effect.approval = effect.after = effect.before = sentinel
    for check in [view.result.check, *(step.check for step in steps)]:
        if check:
            check.detail = sentinel
            check.evidence = [sentinel]
            if audit := check.assessment:
                audit.events = [sentinel]
                audit.violations = [sentinel]
                if audit.stop_reason:
                    audit.stop_reason = sentinel
    assert summary_html(view, steps) == before


def test_unfinished_missing_or_invalid_counts_never_fall_back_to_complete_html(tmp_path):
    db = Journal(tmp_path)
    uid = db.create(RunRequest(goal="只查状态")).id
    with pytest.raises(Conflict):
        export(db, uid, "summary")
    db.abort(uid)
    with pytest.raises(ValueError, match="不支持"):
        export(db, uid, "overview")
    view, steps = read_trace(EXAMPLES / "status-v5.zip")
    with pytest.raises(ValueError, match="不一致"):
        summary_html(view, steps[::-1])
    view.result.check.independent = False
    with pytest.raises(ValueError, match="独立核验"):
        summary_html(view, steps)
    view.result.check.independent = True
    view.result.metrics.actions = view.metrics.actions = -1
    with pytest.raises(ValueError, match="无效计数"):
        summary_html(view, steps)


def test_shareable_document_does_not_fetch_the_frame_column(tmp_path, monkeypatch):
    db = Journal(tmp_path)
    uid = db.create(RunRequest(goal="本机保留")).id
    db.transition(uid, Status.RUNNING)
    reference = read_trace(EXAMPLES / "status-v5.zip")[1][0]
    step = Step(
        index=1,
        observation=reference.observation,
        decision=None,
        outcome=Outcome(ok=False, detail="尚未写入"),
        elapsed_ms=14,
        observe_ms=3,
        plan_ms=11,
        execute_ms=0,
        context_chars=0,
    )
    db.append(uid, step, Metrics(steps=1, elapsed_ms=14))
    assert db.frame(uid, 1)
    db.abort(uid)
    connect = db.connect
    queries = []

    @contextmanager
    def logged():
        with connect() as connection:
            connection.set_trace_callback(queries.append)
            yield connection

    monkeypatch.setattr(db, "connect", logged)
    html = export(db, uid, "summary").decode()
    assert "已取消" in html and "未决策" in html and "本机保留" not in html
    assert [q.split(" FROM ")[0] for q in queries if " FROM steps " in q] == ["SELECT payload"]
    assert db.archive(uid)[1][0].observation.preview
    assert db.archive(uid, include_frames=False)[1][0].observation.preview is None


def test_uncertain_unrecorded_operation_has_priority_over_cancellation(tmp_path):
    db = Journal(tmp_path)
    uid = db.create(RunRequest(goal="预约")).id
    db.abort(uid)
    view, steps = db.archive(uid)
    view.result.write_review = WriteReview(operation="reserve", index=1, recorded=False)
    html = summary_html(view, steps).decode()
    assert "提交待核对" in html and "避免重复提交" in html
    assert "已取消" not in html and "业务写入 0 次" not in html
