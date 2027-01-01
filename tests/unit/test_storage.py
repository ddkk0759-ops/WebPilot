import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from webpilot.models import (
    ActionEffect,
    Metrics,
    Observation,
    Outcome,
    RunRequest,
    RunResult,
    Status,
    Step,
)
from webpilot.storage import Conflict, Journal, MissingRun, Submission
from webpilot.web.replay import zip_trace
from webpilot.web.trace import read_trace


def sample_step(index):
    return Step(
        index=index,
        observation=Observation(url="https://test.invalid/", title="测试", preview=b"frame"),
        decision=None,
        outcome=Outcome(ok=False, detail="测试"),
        elapsed_ms=3,
        observe_ms=1,
        plan_ms=1,
        execute_ms=1,
        context_chars=12,
    )


def test_strict_transitions_and_step_rollback(tmp_path):
    store = Journal(tmp_path)
    item = store.create(RunRequest(goal="测试"))
    uid = item.id
    assert item.status == Status.QUEUED
    with pytest.raises(Conflict):
        store.transition(uid, Status.PAUSED)
    with pytest.raises(Conflict):
        store.append(uid, sample_step(1), Metrics(steps=1))
    with pytest.raises(Conflict):
        store.delete(uid)
    store.transition(uid, Status.RUNNING)
    store.append(uid, sample_step(1), Metrics(steps=1))
    assert store.frame(uid, 1) == b"frame"
    with pytest.raises(sqlite3.IntegrityError):
        store.append(uid, sample_step(1), Metrics(steps=2))
    saved = store.get(uid)
    assert saved.revision == 3 and saved.metrics.steps == 1
    store.transition(uid, Status.PAUSED)
    store.transition(uid, Status.RUNNING)
    store.append(uid, sample_step(2), Metrics(steps=2))
    assert [s.index for s in store.steps(uid, 1)] == [2]
    assert all(s.observation.preview is None for s in store.steps(uid))
    store.abort(uid)
    assert store.get(uid).status == Status.CANCELLED
    with pytest.raises(Conflict):
        store.transition(uid, Status.RUNNING)
    with pytest.raises(Conflict):
        store.append(uid, sample_step(3), Metrics(steps=3))
    store.delete(uid)
    with pytest.raises(MissingRun):
        store.get(uid)
    assert store.steps(uid) == [] and store.frame(uid, 1) is None


def test_only_the_first_terminal_result_is_persisted(tmp_path):
    store = Journal(tmp_path)
    uid = store.create(RunRequest(goal="测试终态")).id
    store.transition(uid, Status.RUNNING)

    def result(code):
        return store.finish(
            RunResult(
                id=uid,
                goal="测试终态",
                status=Status.FAILED,
                metrics=Metrics(steps=1),
                error_code=str(code),
            )
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        values = list(pool.map(result, range(8)))
    assert all(item == store.get(uid) for item in values)
    assert store.get(uid).revision == 3
    assert store.abort(uid).status == Status.FAILED


def test_retried_launch_is_atomic_after_contention_restart_and_a_bound_gym_goal(tmp_path):
    store = Journal(tmp_path)
    raw = RunRequest(scenario="miniwob-click-test")
    normalized = raw.model_copy(update={"goal": "miniwob.click-test"})
    key = "abcdef12-abcd-4321-99ab-abcdef012345"
    submitted = Submission.from_request(key, raw)
    same = Submission.from_request(key.replace("-", "").upper(), raw)
    assert same == submitted and store.submitted(same) is None
    with ThreadPoolExecutor(max_workers=8) as workers:
        views = list(workers.map(lambda _: store.enqueue(normalized, submission=same), range(32)))
    assert len({v.id for v, _ in views}) == 1 and len(store.recent()) == 1
    assert sum(created for _, created in views) == 1
    uid = views[0][0].id
    store.transition(uid, Status.RUNNING)
    store.bind_gym_goal(uid, "Click the button.")
    old = store.abort(uid)
    reopened = Journal(tmp_path)
    assert reopened.submitted(same) == old
    assert reopened.enqueue(normalized, submission=same) == (old, False)
    changed = Submission.from_request(key, raw.model_copy(update={"seed": 111}))
    with pytest.raises(Conflict, match="不同"):
        reopened.enqueue(normalized, submission=changed)
    assert len(reopened.recent()) == 1
    assert submitted.key not in old.model_dump_json()
    reopened.delete(uid)
    assert reopened.submitted(same) is None
    new, created = reopened.enqueue(normalized, submission=same)
    assert created and new.id != uid


def test_dead_writer_recovers_only_its_warning_and_never_invents_a_completed_step(tmp_path):
    code = """
import os
import sys
from pathlib import Path
from webpilot.models import RunRequest, Status
from webpilot.storage import Journal, Recorder
from webpilot.cli import Console

store = Journal(Path(sys.argv[1]))
uid = store.create(RunRequest(goal="本地模拟预约两人")).id
store.transition(uid, Status.RUNNING)
Console(Recorder(store, uid), quiet=True).before_write("reserve")
print(uid, flush=True)
os._exit(37)
"""
    process = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)], capture_output=True, timeout=20, text=True
    )
    assert process.returncode == 37, process.stderr
    uid = process.stdout.strip()
    db = Journal(tmp_path)
    assert db.get(uid).status == Status.RUNNING
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM pending_writes").fetchall()
        assert [dict(row) for row in rows] == [{"run_id": uid, "idx": 1, "operation": "reserve"}]
    db.recover()
    recovered, steps = db.archive(uid)
    assert recovered.status == Status.CANCELLED
    assert recovered.result.error_code == "restart"
    assert "第 1 步预约可能已生效" in recovered.result.reason
    assert recovered.result.write_review.operation == "reserve"
    assert not recovered.result.write_review.recorded
    assert len(db.recent(status=Status.CANCELLED, needs_review=True, query="预约")) == 1
    assert not db.recent(status=Status.UNVERIFIED, needs_review=True)
    assert recovered.metrics.steps == 0 and steps == []
    saved = tmp_path / "crash.zip"
    saved.write_bytes(zip_trace(recovered, steps))
    assert read_trace(saved)[0].result.reason == recovered.result.reason
    db.recover()
    assert recovered == db.get(uid)
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pending_writes").fetchone()[0] == 0


def test_write_checkpoint_survives_rollback_and_requires_a_matching_step(tmp_path):
    store = Journal(tmp_path)
    request = RunRequest(goal="加购并用券")
    uid = store.create(request).id
    with pytest.raises(Conflict):
        store.begin_write(uid, "bag_add")
    store.transition(uid, Status.RUNNING)
    store.append(uid, sample_step(1), Metrics(steps=1))
    store.transition(uid, Status.PAUSED)
    with pytest.raises(Conflict):
        store.begin_write(uid, "bag_add")
    store.transition(uid, Status.RUNNING)
    store.begin_write(uid, "bag_add")
    # A response to a previously dispatched write can still arrive after a pause.
    store.transition(uid, Status.PAUSED)
    store.recover()
    assert store.get(uid).status == Status.PAUSED
    with pytest.raises(Conflict):
        store.begin_write(uid, "bag_add")
    with pytest.raises(Conflict, match="未核实"):
        store.finish(
            RunResult(id=uid, goal=request.goal, status=Status.SUCCEEDED, metrics=Metrics(steps=1))
        )
    step = sample_step(2)
    with pytest.raises(Conflict, match="不匹配"):
        store.append(uid, step, Metrics(steps=2))
    step.outcome = Outcome(
        ok=True,
        detail="收到回执",
        effect=ActionEffect(operation="redeem", status="confirmed", after="模拟回执"),
    )
    with pytest.raises(Conflict, match="不匹配"):
        store.append(uid, step, Metrics(steps=2))
    step.outcome.effect.operation = "bag_add"
    with store.connect() as conn:
        conn.execute(
            """CREATE TRIGGER interrupt BEFORE INSERT ON steps BEGIN
               SELECT RAISE(ABORT, 'simulate failed insert'); END"""
        )
    with pytest.raises(sqlite3.IntegrityError, match="simulate failed insert"):
        store.append(uid, step, Metrics(steps=2))
    with store.connect() as conn:
        conn.execute("DROP TRIGGER interrupt")
        assert conn.execute("SELECT idx FROM pending_writes").fetchone()[0] == 2
    assert store.get(uid).metrics.steps == 1
    store.append(uid, step, Metrics(steps=2))
    store.transition(uid, Status.RUNNING)
    store.begin_write(uid, "redeem")
    saved = store.abort(uid, "internal", "终止")
    assert "第 3 步用券可能已生效" in saved.result.reason
    assert "加购" not in saved.result.reason and saved.metrics.steps == 2
    with pytest.raises(Conflict):
        store.begin_write(uid, "redeem")


def test_recover_only_affects_missing_owners_and_search_is_literal(tmp_path, monkeypatch):
    store = Journal(tmp_path)
    one = store.create(RunRequest(goal="购物袋 50%"))
    two = store.create(RunRequest(goal="Tracking QY-1042"))
    three = store.create(RunRequest(goal="购物袋 500"))
    store.transition(one.id, Status.RUNNING)
    store.transition(two.id, Status.RUNNING)
    store.abort(three.id)
    with store.connect() as db:
        db.execute("UPDATE runs SET owner=-1 WHERE id=?", (one.id,))

    def lookup(pid, sig):
        assert sig == 0
        if pid == -1:
            raise ProcessLookupError
        assert pid == os.getpid()

    monkeypatch.setattr(os, "kill", lookup)
    store.recover()
    assert store.get(one.id).result.error_code == "restart"
    assert store.get(two.id).status == Status.RUNNING
    assert store.get(three.id).result.error_code == "cancelled"
    assert [r.id for r in store.recent(query="50%")] == [one.id]
    assert [r.id for r in store.recent(query="qy-1042", status=Status.RUNNING)] == [two.id]
    assert [r.id for r in store.recent(limit=1, offset=1, query="购物袋")] == [one.id]
    assert len(store.recent(status=Status.CANCELLED)) == 2
    assert not store.recent(query="' OR 'x'='x")
    if os.name == "posix":
        assert store.file.stat().st_mode & 0o077 == 0


def test_env_can_bind_one_goal_before_the_first_step_and_cancel(tmp_path):
    journal = Journal(tmp_path)
    initial = RunRequest(scenario="miniwob-click-test", goal="miniwob.click-test")
    task = journal.create(initial)
    with pytest.raises(Conflict):
        journal.bind_gym_goal(task.id, "Too early")
    journal.transition(task.id, Status.RUNNING)
    paused = journal.transition(task.id, Status.PAUSED)
    bound = journal.bind_gym_goal(task.id, "Click the button.")
    assert bound.goal == "Click the button."
    assert journal.get(task.id).revision == paused.revision + 1
    assert journal.get(task.id).status == Status.PAUSED
    with pytest.raises(Conflict):
        journal.bind_gym_goal(task.id, "Overwrite")
    assert journal.recent(query="miniwob-click")[0].request.goal == bound.goal
    assert journal.recent(query="button.")[0].id == task.id
    final = journal.abort(task.id)
    assert final.result.engine == "browsergym" and final.result.goal == bound.goal

    lab = journal.create(RunRequest(goal="商城目标"))
    journal.transition(lab.id, Status.RUNNING)
    with pytest.raises(Conflict):
        journal.bind_gym_goal(lab.id, "Replacement")
    assert journal.abort(lab.id).result.engine == "playwright"
