"""The asynchronous observe → decide → act → verify loop shared by both backends."""

from __future__ import annotations

import asyncio
from time import perf_counter
from typing import Literal, Protocol, runtime_checkable

from webpilot.agent.completion import ReceiptTracker
from webpilot.agent.context import Turn, make_context
from webpilot.agent.forms import keyboard_activation, submission_issue
from webpilot.agent.memory import TraceMemory
from webpilot.agent.navigation import BagReceipt
from webpilot.agent.planner import ContextAdapter, Planner, PlannerError
from webpilot.browser.network import Blocked
from webpilot.models import (
    Action,
    Check,
    ContextSnapshot,
    Decision,
    Metrics,
    Mode,
    Observation,
    Outcome,
    Policy,
    RunRequest,
    RunResult,
    Status,
    Step,
    Tool,
    Usage,
    WriteOperation,
    WriteReview,
)


class Environment(Protocol):
    async def observe(self, goal: str, *, force_vision: bool = False) -> Observation: ...
    async def act(self, decision: Decision, observation: Observation) -> Outcome: ...
    async def verify(self, observation: Observation, answer: str) -> Check: ...
    def terminal(self) -> Check | None: ...


@runtime_checkable
class EvidenceStopSource(Protocol):
    async def evidence_stop(self, turn: Turn) -> Decision | None: ...


@runtime_checkable
class AnswerSource(Protocol):
    async def reread_for_answer(
        self, old: Observation, confirmed: frozenset[WriteOperation]
    ) -> Observation | None: ...


@runtime_checkable
class InterruptedWriteSource(Protocol):
    """Optional, synchronous evidence from a cancelled action. No browser I/O."""

    def interrupted_write(self) -> Outcome | None: ...


class Events:
    """Optional control and persistence hooks. Keep screenshots out of the model history."""

    async def checkpoint(self) -> None:
        pass

    async def observed(self, index: int, observation: Observation) -> str | None:
        return None

    def before_write(self, operation: WriteOperation) -> None:
        """Optional synchronous checkpoint, after validation and just before dispatch."""

    async def completed(self, step: Step, metrics: Metrics) -> None:
        pass


def ms(started: float) -> int:
    return round((perf_counter() - started) * 1000)


class AgentLoop:
    def __init__(
        self,
        run_id: str,
        request: RunRequest,
        events: Events | None = None,
        *,
        engine: Literal["playwright", "browsergym"] = "playwright",
    ) -> None:
        self.id = run_id
        self.request = request
        self.events = events or Events()
        self.engine = engine
        self.metrics = Metrics()
        self.started = perf_counter()
        self.memory = TraceMemory(goal=request.goal)
        self._force_vision = False
        self._check: Check | None = None
        self._bag_receipt: BagReceipt | None = None
        self.interruption: Outcome | None = None
        self._review: WriteReview | None = None
        self._active_step = 0
        self._phase = "启动浏览器环境"

    def finishing(self) -> None:
        """A deadline during cleanup must not be attributed to the last action."""
        self._active_step = 0
        self._phase = "结束任务"

    def timeout_result(self) -> RunResult:
        """Name the interrupted wait without inventing a step or echoing page content."""
        engine = "BrowserGym " if self.engine == "browsergym" else ""
        step = f"第 {self._active_step} 步" if self._active_step else ""
        reason = f"{engine}{step}{self._phase}时超时"
        if self.interruption:
            reason += "。" + self.interruption.detail
        elif self._review:
            reason += "。提交结果仍待核对，请先核对回执，避免重复提交"
        return self.result(Status.TIMEOUT, reason, "timeout")

    def result(
        self,
        status: Status,
        reason: str,
        code: str | None = None,
        *,
        answer: str = "",
    ) -> RunResult:
        self.metrics.elapsed_ms = ms(self.started)
        return RunResult(
            id=self.id,
            status=status,
            goal=self.request.goal,
            metrics=self.metrics,
            reason=reason,
            answer=answer,
            check=self._check,
            error_code=code,
            engine=self.engine,
            write_review=self._review,
        )

    async def drive(self, env: Environment, planner: Planner) -> RunResult:
        limit = self.request.budget
        receipts = (
            ReceiptTracker(self.request)
            if self.request.finish_from_receipt and self.engine == "playwright"
            else None
        )
        waited_for_form = False
        for index in range(1, limit.steps + 1):
            if self.metrics.usage.tokens >= limit.tokens:
                return self.result(Status.FAILED, "已达到 Token 上限", "token_limit")
            self._active_step = index
            self._phase = "等待继续"
            await self.events.checkpoint()
            step_started = perf_counter()
            self._phase = "读取页面"
            obs = await env.observe(self.request.goal, force_vision=self._force_vision)
            if self.memory.retry_field_on and "vision" not in obs.channels:
                if self.memory.can_retry_field(obs):
                    obs.rationale = "单项查询的页面和字段未变，先用文字纠正格式"
                else:
                    # The anticipated text-only retry no longer applies. Restore
                    # the usual screenshot before the model sees the new page.
                    obs = await env.observe(self.request.goal, force_vision=True)
            observe_ms = ms(step_started)
            self._phase = "记录页面"
            frame = await self.events.observed(index, obs)
            turn = Turn(
                self.request.goal,
                obs,
                self.memory,
                limit.steps - index + 1,
                limit.tokens - self.metrics.usage.tokens,
                make_context(
                    self.request.goal,
                    obs,
                    self.memory,
                    limit.context_chars,
                    limit.steps - index + 1,
                ),
            )
            char_limit = limit.context_chars
            if isinstance(planner, ContextAdapter):
                turn, char_limit = planner.fit_context(turn, char_limit)
            self.metrics.context_chars += len(turn.context)
            snapshot = ContextSnapshot(
                text=turn.context,
                char_limit=char_limit,
                recent_steps=len(self.memory.recent),
                compressed_steps=self.memory.compressions,
                stored_notes=len(
                    self.memory.visual_notes if obs.channels == ["vision"] else self.memory.facts
                ),
                sources=self.memory.facts.sources(obs, turn.context),
                superseded=self.memory.facts.superseded if obs.channels != ["vision"] else 0,
            )
            self.metrics.vision_steps += int("vision" in obs.channels)
            planned = perf_counter()
            decision = self._bag_receipt.propose(obs) if self._bag_receipt else None
            self._bag_receipt = None
            if self.engine == "browsergym" and obs.form_lost:
                if not waited_for_form and turn.remaining_steps > 1:
                    waited_for_form = True
                    decision = Decision(
                        intent="本机等待表单刷新后重新核对，本步未调用模型",
                        action=Action(tool=Tool.WAIT),
                    )
                else:
                    decision = Decision(
                        intent="本机复核表单后停止，本步未调用模型",
                        action=Action(
                            tool=Tool.STOP,
                            value="表单发生变化，无法逐项匹配原文与输入框，已停止提交",
                        ),
                    )
            else:
                waited_for_form = False
            if (
                not decision
                and self.request.stop_on_evidence
                and self.engine == "playwright"
                and isinstance(env, EvidenceStopSource)
            ):
                self._phase = "复核停止条件"
                decision = await env.evidence_stop(turn)
            if (
                not decision
                and receipts
                and isinstance(env, AnswerSource)
                and (candidate := receipts.propose(obs))
            ):
                self._phase = "重读页面回执"
                fresh = await env.reread_for_answer(obs, frozenset(receipts.guard.confirmed))
                if fresh and receipts.propose(fresh) == candidate:
                    decision = candidate
            problem: PlannerError | None = None
            if decision is not None:
                self.metrics.navigation_reuses += int(decision.reused)
                usage = Usage()
            else:
                try:
                    self._phase = (
                        "等待模型决策" if self.request.policy == Policy.MODEL else "等待决策"
                    )
                    decision = await planner.decide(turn)
                except PlannerError as exc:
                    problem = exc
                finally:
                    usage = planner.usage.model_copy()
                    self.metrics.usage.add(usage)
            if decision and self.engine == "browsergym":
                decision = keyboard_activation(decision, obs)
            plan_ms = ms(planned)
            self._phase = "等待继续"
            await self.events.checkpoint()
            executing = perf_counter()
            self._check = None
            answer = ""
            status: Status | None = None
            cancellation: asyncio.CancelledError | None = None
            if self.metrics.usage.tokens > limit.tokens:
                outcome = Outcome(
                    ok=False, code="token_limit", detail="模型使用量已超过 Token 预算，动作未执行"
                )
                status = Status.FAILED
            elif problem:
                outcome = Outcome(ok=False, code=problem.code, detail=str(problem))
                if not problem.retryable:
                    status = Status.FAILED
            elif decision is None:
                raise RuntimeError("策略没有返回决策")
            elif decision.action.tool == Tool.STOP:
                outcome = Outcome(ok=False, code="stopped", detail=decision.action.value)
                status = Status.FAILED
            elif decision.action.tool == Tool.FINISH:
                answer = decision.action.value
                self._phase = "核验回答"
                check = self._check = await env.verify(obs, answer)
                if not check.independent:
                    status = Status.UNVERIFIED
                elif check.assessment and (
                    check.assessment.order is False or check.assessment.effects is False
                ):
                    # Another action cannot undo an out-of-order or extra commit.
                    status = Status.FAILED
                elif check.passed:
                    status = Status.SUCCEEDED
                outcome = Outcome(
                    ok=status == Status.SUCCEEDED,
                    code="verified"
                    if status == Status.SUCCEEDED
                    else "unverified"
                    if not check.independent
                    else "verification_failed",
                    detail=check.detail,
                )
            elif issue := submission_issue(turn.goal, obs, decision.action):
                outcome = Outcome(ok=False, code="precondition", detail=issue)
            elif warning := self.memory.loop(decision.action, obs):
                self.metrics.loops += 1
                outcome = Outcome(ok=False, code="loop", detail=warning)
            else:
                try:
                    if decision.action.tool != Tool.INSPECT:
                        self.metrics.actions += 1
                    self._phase = "执行页面操作"
                    outcome = await env.act(decision, obs)
                    if (
                        outcome.code in {"precondition", "not_sent"}
                        and decision.action.tool != Tool.INSPECT
                    ):
                        self.metrics.actions -= 1
                    if outcome.effect and outcome.effect.status == "unknown":
                        status = Status.UNVERIFIED
                except asyncio.CancelledError as exc:
                    if not isinstance(env, InterruptedWriteSource):
                        raise
                    self.interruption = env.interrupted_write()
                    if not self.interruption:
                        raise
                    outcome = self.interruption
                    cancellation = exc
                    status = Status.UNVERIFIED
                except Blocked as exc:
                    outcome = Outcome(ok=False, code="blocked", detail=str(exc))
                    status = Status.FAILED
                # Gym environments can finish immediately after a browser action.
                if not cancellation and (terminal := env.terminal()):
                    self._check = terminal
                    status = (
                        Status.UNVERIFIED
                        if not terminal.independent
                        else Status.SUCCEEDED
                        if terminal.passed
                        else Status.FAILED
                    )
                    outcome = Outcome(
                        ok=status == Status.SUCCEEDED,
                        code="unverified"
                        if not terminal.independent
                        else "reward"
                        if terminal.passed
                        else "no_reward",
                        detail=terminal.detail,
                    )
                    answer = terminal.detail if terminal.passed else ""
            execute_ms = ms(executing)
            retry = status is None and not outcome.ok
            if retry and (self.metrics.replans >= limit.replans or index == limit.steps):
                status, retry = Status.FAILED, False
            self.metrics.steps = index
            if receipts:
                receipts.record(obs, decision, outcome)
                self.metrics.receipt_answers += int(bool(decision and decision.receipt_answer))
            if outcome.effect and outcome.effect.status == "unknown":
                self._review = WriteReview(
                    operation=outcome.effect.operation, index=index, recorded=True
                )
            self.metrics.replans += int(retry)
            self.metrics.relocations += int(outcome.relocated)
            if self.engine == "playwright" and self.request.reuse_navigation:
                self._bag_receipt = BagReceipt.capture(self.request, obs, outcome)
            self.memory.remember(
                obs,
                decision,
                outcome,
                replan=outcome.detail if retry else "",
                allow_field_retry=(
                    self.engine == "playwright"
                    and self.request.policy == Policy.MODEL
                    and self.request.mode == Mode.AUTO
                ),
            )
            self.metrics.compressions = self.memory.compressions
            self.metrics.elapsed_ms = ms(self.started)
            step = Step(
                index=index,
                observation=obs,
                decision=decision,
                outcome=outcome,
                check=self._check,
                usage=usage,
                elapsed_ms=ms(step_started),
                observe_ms=observe_ms,
                plan_ms=plan_ms,
                execute_ms=execute_ms,
                context_chars=len(turn.context),
                context=snapshot,
                replan=retry,
                frame=frame,
            )
            if not cancellation:
                self._phase = "保存步骤"
            await self.events.completed(step, self.metrics.model_copy(deep=True))
            if cancellation:
                # Preserve the original exception for asyncio.timeout() and task.cancel().
                raise cancellation
            if status is not None:
                return self.result(
                    status,
                    outcome.detail,
                    None if status == Status.SUCCEEDED else outcome.code,
                    answer=answer if status in {Status.SUCCEEDED, Status.UNVERIFIED} else "",
                )
            # Escalate perceptual uncertainty once. Repeated identical failures
            # get textual feedback rather than the same expensive screenshot.
            self._force_vision = bool(decision and decision.action.tool == Tool.INSPECT) or (
                outcome.code
                in {
                    "loop",
                    "stale",
                    "page_changed",
                    "action_timeout",
                    "not_sent",
                    "verification_failed",
                    "invalid_decision",
                }
                # The worker already refreshed the form, including its fields.
                # Let automatic routing inspect that state before requesting an image.
                and not (self.engine == "browsergym" and outcome.code == "not_sent")
                and "vision" not in obs.channels
                and not self.memory.retry_field_on
            )
            self._phase = "等待下一步"
            if problem and problem.code in {"model_http", "model_timeout"}:
                await asyncio.sleep(min(0.5 * 2**self.metrics.replans, 4.0))
            if self.request.pace_ms:
                await asyncio.sleep(self.request.pace_ms / 1000)
        return self.result(Status.FAILED, "已达到最大决策步数", "step_limit")
