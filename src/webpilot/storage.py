"""SQLite run journal. A step, its frame and cumulative metrics commit together."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from webpilot import __version__
from webpilot.agent.loop import Events
from webpilot.browser.network import Blocked
from webpilot.config import ModelConfig
from webpilot.models import (
    Metrics,
    Observation,
    Policy,
    RunRequest,
    RunResult,
    Schema,
    Status,
    Step,
    WriteOperation,
    WriteReview,
)

GYM_PREFIX = "miniwob-"
WRITE_NAMES = {
    "bag_add": "加购",
    "bag_quantity": "修改数量",
    "bag_remove": "移除商品",
    "redeem": "用券",
    "reserve": "预约",
}


class MissingRun(KeyError):
    pass


class Conflict(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Submission:
    """One launch intent. Never include this identifier in exported trajectories."""

    key: str
    payload: str

    @staticmethod
    def normalize(key: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", key, re.I):
            raise ValueError("Idempotency-Key 必须是 32 位十六进制值或标准 UUID")
        return key.replace("-", "").lower()

    @classmethod
    def from_request(cls, key: str, request: RunRequest) -> Submission:
        # Hash the original typed request. A seeded environment may replace its
        # goal during execution, and a retry must still resolve to that same run.
        payload = hashlib.sha256(request.model_dump_json().encode()).hexdigest()
        return cls(cls.normalize(key), payload)


class Profile(Schema):
    """Persist the chosen model, never its endpoint or credentials."""

    version: str
    model: str | None = None
    local: bool | None = None
    response_format: str | None = None

    @classmethod
    def from_request(cls, request: RunRequest, model: ModelConfig | None) -> Profile:
        if request.policy != Policy.MODEL or not model:
            return cls(version=__version__)
        return cls(
            version=__version__,
            model=model.model,
            local=model.local,
            response_format=model.response_format,
        )


class RunView(Schema):
    id: str
    created_at: datetime
    updated_at: datetime
    status: Status
    request: RunRequest
    metrics: Metrics
    result: RunResult | None
    revision: int
    profile: Profile | None = None


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _view(row: sqlite3.Row | None) -> RunView:
    if row is None:
        raise MissingRun("未找到任务")
    return RunView(
        id=row["id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        request=RunRequest.model_validate_json(row["request"]),
        status=Status(row["status"]),
        metrics=Metrics.model_validate_json(row["metrics"]),
        result=RunResult.model_validate_json(row["result"]) if row["result"] else None,
        revision=row["revision"],
        profile=Profile.model_validate_json(row["profile"]) if row["profile"] else None,
    )


class Journal:
    def __init__(self, directory: Path) -> None:
        directory.mkdir(mode=0o700, exist_ok=True, parents=True)
        self.file = directory / "runs.sqlite3"
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    request TEXT NOT NULL,
                    metrics TEXT NOT NULL,
                    result TEXT,
                    profile TEXT,
                    owner INTEGER NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS by_time ON runs(created_at DESC);
                CREATE TABLE IF NOT EXISTS steps (
                    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                    idx INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    frame BLOB,
                    PRIMARY KEY (run_id, idx)
                );
                CREATE TABLE IF NOT EXISTS pending_writes (
                    run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
                    idx INTEGER NOT NULL,
                    operation TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS submissions (
                    request_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    run_id TEXT NOT NULL UNIQUE REFERENCES runs(id) ON DELETE CASCADE
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            if "profile" not in {row["name"] for row in db.execute("PRAGMA table_info(runs)")}:
                db.execute("ALTER TABLE runs ADD COLUMN profile TEXT")
        if os.name == "posix":
            self.file.chmod(0o600)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.file, timeout=3)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, request: RunRequest, *, model: ModelConfig | None = None) -> RunView:
        return self.enqueue(request, model=model)[0]

    @staticmethod
    def _submitted(db: sqlite3.Connection, submission: Submission) -> RunView | None:
        entry = db.execute(
            """SELECT runs.*, submissions.payload AS submitted_payload
               FROM submissions JOIN runs ON submissions.run_id = runs.id
               WHERE request_key=?""",
            (submission.key,),
        ).fetchone()
        if entry is None:
            return None
        if entry["submitted_payload"] != submission.payload:
            raise Conflict("同一提交编号已用于不同的任务或配置，请使用新的提交编号")
        return _view(entry)

    def submitted(self, submission: Submission) -> RunView | None:
        with self.connect() as db:
            return self._submitted(db, submission)

    def submission_id(self, key: str) -> str | None:
        """Read an existing mapping without enqueueing or disclosing the original request."""
        with self.connect() as db:
            row = db.execute(
                "SELECT run_id FROM submissions WHERE request_key=?", (Submission.normalize(key),)
            ).fetchone()
            return str(row["run_id"]) if row else None

    def enqueue(
        self,
        request: RunRequest,
        *,
        model: ModelConfig | None = None,
        submission: Submission | None = None,
    ) -> tuple[RunView, bool]:
        """Return the run and whether this caller is responsible for starting it."""
        uid = uuid4().hex
        instant = now()
        profile = Profile.from_request(request, model)
        with self.connect() as db:
            if submission:
                db.execute("BEGIN IMMEDIATE")
                if existing := self._submitted(db, submission):
                    return existing, False
            db.execute(
                """INSERT INTO runs(id,created_at,updated_at,status,request,metrics,owner,profile)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (
                    uid,
                    instant,
                    instant,
                    Status.QUEUED,
                    request.model_dump_json(),
                    Metrics().model_dump_json(),
                    os.getpid(),
                    profile.model_dump_json(),
                ),
            )
            if submission:
                db.execute(
                    "INSERT INTO submissions(request_key, payload, run_id) VALUES(?,?,?)",
                    (submission.key, submission.payload, uid),
                )
            return _view(db.execute("SELECT * FROM runs WHERE id=?", (uid,)).fetchone()), True

    def get(self, uid: str) -> RunView:
        with self.connect() as db:
            return _view(db.execute("SELECT * FROM runs WHERE id=?", (uid,)).fetchone())

    def recent(
        self,
        limit: int = 40,
        offset: int = 0,
        *,
        query: str = "",
        status: Status | None = None,
        needs_review: bool = False,
        only_ids: list[str] | None = None,
    ) -> list[RunView]:
        query = query.strip()
        with self.connect() as db:
            rows = db.execute(
                """SELECT * FROM runs
                   WHERE (? IS NULL OR status = ?)
                   AND (NOT ? OR json_type(result, '$.write_review') = 'object')
                   AND (? OR id IN (SELECT value FROM json_each(?)))
                   AND (? = '' OR instr(id, lower(?)) > 0
                        OR instr(lower(json_extract(request, '$.goal')), lower(?)) > 0
                        OR instr(lower(json_extract(request, '$.scenario')), lower(?)) > 0)
                   ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?""",
                (
                    status,
                    status,
                    needs_review,
                    only_ids is None,
                    json.dumps(only_ids or []),
                    query,
                    query,
                    query,
                    query,
                    limit,
                    offset,
                ),
            )
            return [_view(row) for row in rows]

    def bind_gym_goal(self, uid: str, goal: str) -> RunRequest:
        """A seeded environment supplies its own goal once, before the first action."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            view = _view(db.execute("SELECT * FROM runs WHERE id=?", (uid,)).fetchone())
            scenario = view.request.scenario or ""
            if (
                view.status not in (Status.RUNNING, Status.PAUSED)
                or view.metrics.steps
                or not scenario.startswith(GYM_PREFIX)
                or view.request.goal != "miniwob." + scenario.removeprefix(GYM_PREFIX)
                or not goal.strip()
                or goal.strip() == view.request.goal
            ):
                raise Conflict("只能在环境启动后、执行第一步前绑定一次目标")
            request = RunRequest.model_validate({**view.request.model_dump(), "goal": goal})
            db.execute(
                "UPDATE runs SET request=?,updated_at=?,revision=revision+1 WHERE id=?",
                (request.model_dump_json(), now(), uid),
            )
            return request

    def transition(self, uid: str, status: Status) -> RunView:
        allowed = {
            Status.RUNNING: {Status.QUEUED, Status.PAUSED},
            Status.PAUSED: {Status.RUNNING},
        }
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = _view(db.execute("SELECT * FROM runs WHERE id=?", (uid,)).fetchone())
            if prior.status not in allowed.get(status, set()):
                raise Conflict(f"无法从 {prior.status} 切换为 {status}")
            db.execute(
                "UPDATE runs SET status=?,updated_at=?,revision=revision+1 WHERE id=?",
                (status, now(), uid),
            )
            return _view(db.execute("SELECT * FROM runs WHERE id=?", (uid,)).fetchone())

    def begin_write(self, uid: str, operation: WriteOperation) -> None:
        """Leave a durable marker before dispatch. A crash may skip all Python cleanup."""
        if operation not in WRITE_NAMES:
            raise Conflict("未知提交类型")
        with self.connect() as db:
            # Never wait seconds for a lock between the page check and dispatch.
            db.execute("PRAGMA busy_timeout=50")
            count = db.execute(
                """INSERT OR IGNORE INTO pending_writes(run_id, idx, operation)
                   SELECT id, json_extract(metrics, '$.steps') + 1, ? FROM runs
                   WHERE id=? AND result IS NULL AND status=? AND owner=?""",
                (operation, uid, Status.RUNNING, os.getpid()),
            ).rowcount
            if count != 1:
                raise Conflict("任务未运行或有尚未保存的提交")

    def append(self, uid: str, step: Step, metrics: Metrics) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            pending = db.execute(
                "SELECT idx, operation FROM pending_writes WHERE run_id=?", (uid,)
            ).fetchone()
            if pending:
                effect = step.outcome.effect
                if (
                    pending["idx"] != step.index
                    or metrics.steps != step.index
                    or not effect
                    or pending["operation"] != effect.operation
                ):
                    raise Conflict("提交标记与待保存的步骤不匹配")
                # Removal, the step, its frame and counters must commit together.
                db.execute("DELETE FROM pending_writes WHERE run_id=?", (uid,))
            count = db.execute(
                """UPDATE runs SET metrics=?,updated_at=?,revision=revision+1
                   WHERE id=? AND result IS NULL AND status IN (?,?)""",
                (metrics.model_dump_json(), now(), uid, Status.RUNNING, Status.PAUSED),
            ).rowcount
            if count != 1:
                raise Conflict("任务已经结束或尚未开始")
            db.execute(
                "INSERT INTO steps(run_id, idx, payload, frame) VALUES(?,?,?,?)",
                (uid, step.index, step.model_dump_json(), step.observation.preview),
            )

    def finish(self, result: RunResult) -> RunView:
        if not result.status.terminal:
            raise Conflict("只能写入最终结果")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            pending = db.execute(
                """SELECT idx, operation, metrics FROM pending_writes JOIN runs ON run_id=id
                   WHERE run_id=? AND result IS NULL""",
                (result.id,),
            ).fetchone()
            if pending:
                if result.status == Status.SUCCEEDED:
                    raise Conflict("还有未核实的提交，无法记录成功")
                name = WRITE_NAMES.get(pending["operation"], "提交")
                warning = f"第 {pending['idx']} 步{name}可能已生效，未保存完整回执。请先核对，避免重复提交"
                result = result.model_copy(
                    update={
                        "reason": "。".join(filter(None, [result.reason, warning])),
                        "metrics": Metrics.model_validate_json(pending["metrics"]),
                        "write_review": WriteReview(
                            index=pending["idx"], operation=pending["operation"], recorded=False
                        ),
                    }
                )
                db.execute("DELETE FROM pending_writes WHERE run_id=?", (result.id,))
            db.execute(
                """UPDATE runs SET status=?,updated_at=?,metrics=?,result=?,revision=revision+1
                   WHERE id=? AND result IS NULL""",
                (
                    result.status,
                    now(),
                    result.metrics.model_dump_json(),
                    result.model_dump_json(),
                    result.id,
                ),
            )
            return _view(db.execute("SELECT * FROM runs WHERE id=?", (result.id,)).fetchone())

    def abort(self, uid: str, code: str = "cancelled", detail: str = "任务已取消") -> RunView:
        current = self.get(uid)
        status = Status.CANCELLED if code in {"cancelled", "restart"} else Status.FAILED
        review = None
        if not current.status.terminal and current.metrics.steps:
            last = self.steps(uid, after=current.metrics.steps - 1)
            if last and last[0].outcome.code == "write_unknown":
                detail += "。" + last[0].outcome.detail
                if effect := last[0].outcome.effect:
                    review = WriteReview(
                        operation=effect.operation, index=last[0].index, recorded=True
                    )
        return self.finish(
            RunResult(
                id=uid,
                goal=current.request.goal,
                metrics=current.metrics,
                status=status,
                engine="browsergym"
                if (current.request.scenario or "").startswith(GYM_PREFIX)
                else "playwright",
                reason=detail,
                error_code=code,
                write_review=review,
            )
        )

    def recover(self) -> None:
        """Only interrupt runs whose writing process has actually exited."""
        with self.connect() as db:
            active = db.execute("SELECT id, owner FROM runs WHERE result IS NULL").fetchall()
        for row in active:
            try:
                os.kill(row["owner"], 0)
            except ProcessLookupError:
                self.abort(row["id"], "restart", "上次运行进程已退出，保留已完成步骤")
            except PermissionError:
                continue

    def steps(self, uid: str, after: int = 0) -> list[Step]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT payload FROM steps WHERE run_id=? AND idx>? ORDER BY idx",
                (uid, after),
            )
            return [Step.model_validate_json(row["payload"]) for row in rows]

    def frame(self, uid: str, index: int) -> bytes | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT frame FROM steps WHERE run_id=? AND idx=?",
                (uid, index),
            ).fetchone()
            return bytes(row["frame"]) if row and row["frame"] else None

    def archive(self, uid: str, *, include_frames: bool = True) -> tuple[RunView, list[Step]]:
        """Read the terminal result, ordered trace and optional frames in one snapshot."""
        with self.connect() as db:
            db.execute("BEGIN")
            view = _view(db.execute("SELECT * FROM runs WHERE id=?", (uid,)).fetchone())
            if not view.status.terminal:
                raise Conflict("请等任务结束后再导出")
            steps = []
            query = (
                "SELECT payload,frame FROM steps WHERE run_id=? ORDER BY idx"
                if include_frames
                else "SELECT payload FROM steps WHERE run_id=? ORDER BY idx"
            )
            for row in db.execute(query, (uid,)):
                step = Step.model_validate_json(row["payload"])
                if include_frames:
                    step.observation.preview = row["frame"]
                steps.append(step)
        return view, steps

    def delete(self, uid: str) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            view = _view(db.execute("SELECT * FROM runs WHERE id=?", (uid,)).fetchone())
            if not view.status.terminal:
                raise Conflict("进行中的任务不能删除，请先取消")
            db.execute("DELETE FROM runs WHERE id=?", (uid,))


class Recorder(Events):
    """No persistent image is attached when recording is disabled."""

    def __init__(self, journal: Journal, uid: str) -> None:
        self.journal = journal
        self.uid = uid

    def before_write(self, operation: WriteOperation) -> None:
        try:
            self.journal.begin_write(self.uid, operation)
        except (sqlite3.Error, Conflict, OSError) as exc:
            raise Blocked("无法保存本地提交记录，本次操作未发送") from exc

    async def observed(self, index: int, observation: Observation) -> str | None:
        if observation.preview:
            return f"/api/runs/{self.uid}/frames/{index}"
        return None

    async def completed(self, step: Step, metrics: Metrics) -> None:
        self.journal.append(self.uid, step, metrics)
