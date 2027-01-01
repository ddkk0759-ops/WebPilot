"""Single-process run scheduler, cooperative pause, and live state notifications."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import uuid4

from playwright.async_api import Browser, Error
from pydantic import Field

from webpilot.browser.session import chromium
from webpilot.config import Settings
from webpilot.eval.gym import check_gym, run_gym
from webpilot.eval.miniwob import (
    BENCH_TASKS,
    CATALOG_SHA256,
    PANEL_TASKS,
    PANELS_SHA256,
    TASKS,
    fixture_digest,
)
from webpilot.lab.intent import mentions_order, parse_goal, prepare_request
from webpilot.models import (
    Metrics,
    Mode,
    Observation,
    Policy,
    RunRequest,
    RunResult,
    Schema,
    Status,
    Step,
    WriteOperation,
)
from webpilot.runtime import run
from webpilot.storage import GYM_PREFIX, Conflict, Journal, Recorder, RunView, Submission

log = logging.getLogger(__name__)
Command = Literal["pause", "resume", "step", "cancel"]


class Busy(Conflict):
    pass


class ReviewGoal(ValueError):
    """No job was accepted. The operator may review the original draft."""


class GymInfo(Schema):
    tasks: tuple[str, ...] = TASKS
    available: bool
    reason: str = ""
    bundled_setup: bool = False
    panel_notice: str = Field(default="", exclude_if=lambda value: not value)


def gym_info() -> GymInfo:
    """The web UI only opens the project's fixed offline fixture set."""
    try:
        root = check_gym(TASKS)
        if fixture_digest(root, TASKS) != CATALOG_SHA256:
            return GymInfo(
                available=False,
                reason="本地页面与配套版本不同。自定义 MiniWoB++ 环境请使用命令行。",
            )
    except ValueError as exc:
        # A basic source install can lack both packages and fixtures. The setup script
        # installs both, but should never be suggested to repair a custom location.
        if (
            not os.environ.get("MINIWOB_URL")
            and Path(__file__).resolve().parents[2] == Path.cwd()
            and os.access("scripts/setup.sh", os.X_OK)
        ):
            return GymInfo(
                available=False,
                reason="评测环境安装不完整。在项目根目录运行以下命令，安装 BrowserGym 和配套网页后重启工作台。",
                bundled_setup=True,
            )
        return GymInfo(available=False, reason=str(exc))
    except OSError:
        return GymInfo(available=False, reason="无法读取本机 MiniWoB++ 环境")
    # Preserve the ten-task catalog on a partial install. A larger manifest
    # also checks the UI library, its overrides and the accordion icons.
    try:
        if fixture_digest(root, PANEL_TASKS) == PANELS_SHA256:
            return GymInfo(tasks=BENCH_TASKS, available=True)
    except (OSError, ValueError):
        pass
    return GymInfo(
        available=True,
        panel_notice="四项区域导航所需的网页或资源未通过版本检查。其余任务可正常使用。",
    )


def gym_task(request: RunRequest) -> str | None:
    scenario = request.scenario or ""
    if not scenario.startswith(GYM_PREFIX):
        return None
    name = scenario.removeprefix(GYM_PREFIX)
    if name not in BENCH_TASKS:
        raise ValueError("不支持的 MiniWoB++ 任务编号")
    return name


class WriteProgress(Schema):
    operation: WriteOperation
    phase: Literal["held", "started", "approval"]
    summary: str = Field(default="", max_length=180, exclude_if=lambda value: not value)
    ticket: str = Field(default="", exclude_if=lambda value: not value)
    deadline: datetime | None = Field(default=None, exclude_if=lambda value: value is None)


class Approval(Schema):
    index: int = Field(ge=1, strict=True)
    ticket: str = Field(pattern=r"^[a-f0-9]{32}$")


class Preview(Schema):
    index: int
    title: str
    url: str
    frame: str | None
    width: int
    height: int
    channels: list[str]
    rationale: str
    write: WriteProgress | None = None


WaitReason = Literal["model", "capacity", "browser", "environment"]


class Waiting(Schema):
    """A scheduler snapshot. No identifiers, prompts or tickets from other runs."""

    reason: WaitReason
    capacity: int
    paused: int
    awaiting_approval: int


class Live(Schema):
    run: RunView
    pending: Preview | None = None
    waiting: Waiting | None = Field(default=None, exclude_if=lambda value: value is None)
    sequence: int = Field(default=0, ge=0, exclude_if=lambda value: value == 0)


class HistoryEntry(RunView):
    # Summaries never contain a ticket or a second copy of the live proposal.
    awaiting_approval: bool = Field(default=False, exclude_if=lambda value: not value)


class Job(Recorder):
    def __init__(self, manager: Manager, view: RunView) -> None:
        super().__init__(manager.journal, view.id)
        self.manager = manager
        self.request = view.request
        self.sequence = 0
        self.waiting: WaitReason | None = (
            "model" if self.request.policy == Policy.MODEL else "capacity"
        )
        self.gate = asyncio.Event()
        self.gate.set()
        self.pause_after = False
        self.pending: Preview | None = None
        self.frame: bytes | None = None
        self.task: asyncio.Task[None] | None = None
        self.decision: asyncio.Future[bool] | None = None
        self.deadline: datetime | None = None

    async def checkpoint(self) -> None:
        # A second pause may arrive before a woken waiter is scheduled.
        while not self.gate.is_set():
            await self.gate.wait()

    async def wait_before_write(self, operation: WriteOperation) -> bool:
        """True means a pause invalidated the completed preflight checks."""
        if self.gate.is_set():
            return False
        if self.pending:
            self.pending.write = WriteProgress(operation=operation, phase="held")
            self.manager.notify(self.uid)
        await self.checkpoint()
        if self.pending:
            self.pending.write = None
            self.manager.notify(self.uid)
        return True

    async def confirm_write(self, operation: WriteOperation, summary: str) -> bool:
        """Hold only this write. Neither resume nor step can release the decision."""
        if not self.request.confirm_writes or not self.pending or self.decision:
            return False
        self.journal.transition(self.uid, Status.PAUSED)
        self.gate.clear()
        self.pending.write = WriteProgress(
            operation=operation,
            phase="approval",
            summary=summary,
            ticket=uuid4().hex,
            deadline=self.deadline,
        )
        self.decision = asyncio.get_running_loop().create_future()
        self.manager.notify(self.uid)
        try:
            return await self.decision
        finally:
            self.decision = None

    def before_write(self, operation: WriteOperation) -> None:
        super().before_write(operation)
        if self.pending:
            self.pending.write = WriteProgress(operation=operation, phase="started")
            self.manager.notify(self.uid)

    async def observed(self, index: int, observation: Observation) -> str | None:
        path = await super().observed(index, observation)
        self.waiting = None
        self.pending = Preview(
            index=index,
            title=observation.title,
            url=observation.url,
            frame=path,
            width=observation.width,
            height=observation.height,
            channels=observation.channels,
            rationale=observation.rationale,
        )
        self.frame = observation.preview
        self.manager.notify(self.uid)
        return path

    async def completed(self, step: Step, metrics: Metrics) -> None:
        await super().completed(step, metrics)
        self.pending = self.frame = None
        if self.pause_after:
            self.pause_after = False
            if self.gate.is_set():
                self.gate.clear()
                self.journal.transition(self.uid, Status.PAUSED)
        self.manager.notify(self.uid)


class Manager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.journal = Journal(settings.data_dir)
        self.journal.recover()
        self.jobs: dict[str, Job] = {}
        self._listeners: dict[str, set[asyncio.Event]] = {}
        self._last_pauses = (0, 0)
        self._permits = asyncio.Semaphore(settings.concurrency)
        self._models = asyncio.Semaphore(1)
        self._launch = asyncio.Lock()
        self._stack = AsyncExitStack()
        self._browser: Browser | None = None
        self._closing = False

    async def _get_browser(self) -> Browser:
        async with self._launch:
            if self._browser and self._browser.is_connected():
                return self._browser
            if self._browser:
                # Release the stale Playwright driver now, before creating another.
                self._browser = None
                with suppress(Error):
                    await self._stack.aclose()
            self._browser = await self._stack.enter_async_context(chromium(self.settings))
            return self._browser

    async def close(self) -> None:
        self._closing = True
        tasks = []
        for job in list(self.jobs.values()):
            if job.task and not job.task.done():
                if not job.task.cancelling():
                    job.task.cancel()
                tasks.append(job.task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self._stack.aclose()

    def submit(self, request: RunRequest, *, idempotency_key: str | None = None) -> RunView:
        if self._closing:
            raise Busy("服务正在停止，无法接受新任务")
        if request.start_url:
            raise ValueError("控制台仅允许内置站点，自定义站点需在 CLI 单独配置")
        submission = None
        if idempotency_key is not None:
            submission = Submission.from_request(idempotency_key, request)
            # Retrieving an accepted run must not require free queue capacity,
            # a working model, or a second environment initialization.
            if existing := self.journal.submitted(submission):
                return existing
        gym = gym_task(request)
        if gym:
            if request.goal or any(
                (
                    request.expect_answer,
                    request.expect_text,
                    request.expect_title,
                    request.expect_url,
                )
            ):
                raise ValueError("MiniWoB++ 的目标和奖励由环境生成，请留空指令和额外验收条件")
            info = gym_info()
            if not info.available:
                raise ValueError(info.reason)
            if gym not in info.tasks:
                raise ValueError(info.panel_notice or "该 MiniWoB++ 任务暂不可用")
            request = request.model_copy(update={"goal": "miniwob." + gym})
        else:
            try:
                request = prepare_request(request)
            except ValueError as exc:
                if not request.scenario and mentions_order(request.goal):
                    raise ReviewGoal(str(exc)) from exc
                raise
        if request.policy == Policy.MODEL and not self.settings.enable_web_model:
            raise ValueError("服务端尚未开启网页模型调用")
        if request.policy == Policy.LOCAL:
            if request.mode == Mode.VISION:
                raise ValueError("纯视觉需要模型策略")
            if not gym and parse_goal(request.goal) is None:
                raise ReviewGoal("规则无法识别该目标，请先核对指令或从示例开始修改")
        if len(self.jobs) >= self.settings.queue_size:
            raise Busy("执行队列已满，请稍后再试")
        view, created = self.journal.enqueue(
            request, model=self.settings.model, submission=submission
        )
        if not created:
            return view
        job = self.jobs[view.id] = Job(self, view)
        job.task = asyncio.create_task(self._work(job), name=f"webpilot-{view.id}")
        job.task.add_done_callback(lambda task: self._remove(view.id, task))
        return view

    def _remove(self, uid: str, task: asyncio.Task[None]) -> None:
        # Cancelled workers may append a final, unconfirmed write as they unwind.
        # This callback also runs for jobs cancelled before _work ever started.
        if task.cancelled():
            self.journal.abort(uid, detail="服务已停止" if self._closing else "任务已取消")
        self.jobs.pop(uid, None)
        self.notify(uid)

    async def _gym_episode(self, job: Job, task: str) -> RunResult:
        """Start the same isolated worker as the benchmark, with a journal-owned run ID."""
        req = job.request

        def bind(goal: str) -> None:
            job.request = self.journal.bind_gym_goal(job.uid, goal)
            job.waiting = None
            self.notify(job.uid)

        result = await run_gym(
            task,
            seed=req.seed,
            mode=req.mode,
            policy=req.policy,
            budget=req.budget,
            record=req.record,
            settings=self.settings,
            events=job,
            run_id=job.uid,
            pace_ms=req.pace_ms,
            on_goal=bind,
        )
        # Worker diagnostics may contain environment details. The public API gets a fixed message.
        if result.error_code == "gym_worker":
            result.reason = "BrowserGym 运行失败，请检查环境与浏览器"
        return result

    async def _work(self, job: Job) -> None:
        try:
            async with AsyncExitStack() as stack:
                if job.request.policy == Policy.MODEL:
                    await stack.enter_async_context(self._models)
                    job.waiting = "capacity"
                    self.notify(job.uid)
                await stack.enter_async_context(self._permits)
                task = gym_task(job.request)
                job.waiting = "environment" if task else "browser"
                self.journal.transition(job.uid, Status.RUNNING)
                self.notify(job.uid)
                if task:
                    # A queued job can outlive an install or a fixture refresh.
                    info = gym_info()
                    if not info.available or task not in info.tasks:
                        self.journal.abort(
                            job.uid,
                            "gym_unavailable",
                            info.reason or info.panel_notice or "MiniWoB++ 的本机环境已变化",
                        )
                        return
                    result = await self._gym_episode(job, task)
                else:
                    browser = await self._get_browser()
                    job.waiting = None
                    self.notify(job.uid)
                    # Display only. The runtime enforces its own monotonic timeout.
                    job.deadline = datetime.now(UTC) + timedelta(seconds=job.request.budget.seconds)
                    result = await run(
                        job.request,
                        settings=self.settings,
                        events=job,
                        browser=browser,
                        run_id=job.uid,
                    )
                if (
                    result.status == Status.TIMEOUT
                    and job.pending
                    and job.pending.write
                    and job.pending.write.phase == "approval"
                ):
                    result.reason = "等待确认时已达任务时限，本次操作未发送。先前已完成的步骤保留。"
                self.journal.finish(result)
        except Error:
            self.journal.abort(
                job.uid, "browser_error", "Chromium 启动失败，请检查 Playwright 安装"
            )
        except Exception:
            log.exception("Run %s failed", job.uid)
            self.journal.abort(job.uid, "internal", "执行服务出现异常，已保存先前步骤")
        finally:
            job.pending = job.frame = None
            self.notify(job.uid)

    def _pauses(self) -> tuple[int, int]:
        paused = [job for job in self.jobs.values() if not job.gate.is_set()]
        approvals = sum(job.decision is not None and not job.decision.done() for job in paused)
        return len(paused), approvals

    def _wake(self, uid: str) -> None:
        if job := self.jobs.get(uid):
            job.sequence += 1
        for signal in self._listeners.get(uid, set()):
            signal.set()

    def notify(self, uid: str) -> None:
        self._wake(uid)
        # Other tasks do not change this run's saved revision. Wake queued
        # views, and only when their actionable pause counters have changed.
        pauses = self._pauses()
        if pauses != self._last_pauses:
            self._last_pauses = pauses
            for queued in self.jobs.values():
                if queued.uid != uid and queued.waiting in ("model", "capacity"):
                    self._wake(queued.uid)

    @asynccontextmanager
    async def watch(self, uid: str) -> AsyncIterator[asyncio.Event]:
        signal = asyncio.Event()
        listeners = self._listeners.setdefault(uid, set())
        listeners.add(signal)
        try:
            yield signal
        finally:
            listeners.discard(signal)
            if not listeners:
                self._listeners.pop(uid, None)

    def live(self, uid: str) -> Live:
        view = self.journal.get(uid)
        job = self.jobs.get(uid)
        if not job or view.status.terminal:
            return Live(run=view)
        waiting = None
        if job.waiting and view.status != Status.PAUSED:
            paused, approvals = self._pauses() if view.status == Status.QUEUED else (0, 0)
            waiting = Waiting(
                reason=job.waiting,
                capacity=self.settings.concurrency,
                paused=paused,
                awaiting_approval=approvals,
            )
        return Live(run=view, pending=job.pending, waiting=waiting, sequence=job.sequence)

    def history(
        self,
        limit: int,
        offset: int,
        query: str,
        status: Status | None,
        needs_review: bool,
        awaiting_approval: bool,
    ) -> list[HistoryEntry]:
        waiting = {
            uid for uid, job in self.jobs.items() if job.decision and not job.decision.done()
        }
        views = self.journal.recent(
            limit,
            offset,
            query=query,
            status=status,
            needs_review=needs_review,
            only_ids=list(waiting) if awaiting_approval else None,
        )
        result = []
        for view in views:
            entry = HistoryEntry.model_validate(view, from_attributes=True)
            entry.awaiting_approval = view.status == Status.PAUSED and view.id in waiting
            result.append(entry)
        return result

    def frame(self, uid: str, index: int) -> bytes | None:
        job = self.jobs.get(uid)
        if job and job.pending and job.pending.index == index:
            return job.frame
        return self.journal.frame(uid, index)

    def approve(self, uid: str, approval: Approval) -> RunView:
        """Consume a single live prompt; a stale tab cannot approve its successor."""
        view = self.journal.get(uid)
        job = self.jobs.get(uid)
        if (
            self._closing
            or not job
            or not job.task
            or job.task.cancelling()
            or not job.request.confirm_writes
            or view.status != Status.PAUSED
            or not job.pending
            or not job.pending.write
            or job.pending.write.phase != "approval"
            or job.pending.index != approval.index
            or job.pending.write.ticket != approval.ticket
            or not job.decision
            or job.decision.done()
        ):
            raise Conflict("这次确认已过期或与当前步骤不符，请查看最新状态")
        view = self.journal.transition(uid, Status.RUNNING)
        job.pending.write = None
        job.gate.set()
        job.decision.set_result(True)
        self.notify(uid)
        return view

    async def control(self, uid: str, command: Command) -> RunView:
        view = self.journal.get(uid)
        job = self.jobs.get(uid)
        if view.status.terminal or not job or not job.task:
            raise Conflict("该任务已结束或由其他客户端运行")
        if command != "cancel" and job.decision and not job.decision.done():
            raise Conflict("该步骤等待本次确认，请核对提交内容或终止任务")
        if command == "cancel":
            if not job.task.cancelling():
                job.task.cancel()
            await asyncio.gather(job.task, return_exceptions=True)
            view = self.journal.get(uid)
        elif command == "pause":
            view = self.journal.transition(uid, Status.PAUSED)
            job.pause_after = False
            job.gate.clear()
        else:
            if view.status != Status.PAUSED:
                raise Conflict("仅暂停的任务可继续或单步执行")
            view = self.journal.transition(uid, Status.RUNNING)
            job.pause_after = command == "step"
            job.gate.set()
        self.notify(uid)
        return view
