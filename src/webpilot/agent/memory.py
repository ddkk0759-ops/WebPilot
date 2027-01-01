"""Bounded episodic memory, grounded facts and page-aware loop detection."""

from __future__ import annotations

import re
from collections import Counter, deque
from dataclasses import dataclass

from webpilot.agent.facts import FactBook
from webpilot.agent.panels import PanelProgress
from webpilot.agent.recovery import field_retry
from webpilot.agent.times import TimeQuery, followed_time_link
from webpilot.agent.timetable import WeekdayQuery
from webpilot.models import Action, Decision, Observation, Outcome, Tool


def plain(text: str) -> str:
    return re.sub(r"[\s·¥￥:：,，。-]", "", text).casefold()


@dataclass(frozen=True, slots=True)
class Record:
    step: int
    page: str
    action: str
    intent: str
    ok: bool
    detail: str
    state: str
    signature: str
    changed: bool | None
    filled_field: tuple[str, str] | None = None

    def line(self) -> str:
        verdict = "✓" if self.ok else "×"
        return f"{self.step} {self.page} {self.action} {verdict} {self.detail}"


class TraceMemory:
    def __init__(self, recent: int = 5, max_facts: int = 10, *, goal: str = "") -> None:
        if recent < 1 or max_facts < 1:
            raise ValueError("记忆容量必须为正数")
        self.recent: deque[Record] = deque(maxlen=recent)
        self.facts = FactBook(max_facts, goal)
        self.panels = PanelProgress()
        self.visual_notes: deque[str] = deque(maxlen=min(max_facts, 4))
        self.plan: list[str] = []
        self._transitions: deque[tuple[str, str]] = deque(maxlen=18)
        self._last_unchanged: tuple[str, str] | None = None
        self._summary: Counter[str] = Counter()
        self._pages: deque[str] = deque(maxlen=5)
        self.compressions = 0
        self.replan = ""
        self.step = 0
        self.time_query: TimeQuery | WeekdayQuery | None = None
        self.retry_field_on: tuple[str, str] | None = None

    def can_retry_field(self, obs: Observation) -> bool:
        return self.retry_field_on == (obs.url, obs.fingerprint) and field_retry(
            self.facts.goal, obs
        )

    def loop(self, action: Action, obs: Observation) -> str | None:
        if action.tool in {Tool.STOP, Tool.FINISH}:
            return None
        pair = (obs.fingerprint, action.signature(obs))
        prev = list(self._transitions)
        if action.tool != Tool.WAIT and pair == self._last_unchanged:
            return "页面未改变，已拦截相同操作。请改选控件或重新观察"
        # Stop the third traversal of A, A→B, A→B→C, ... despite transient element ids.
        for period in range(1, min(len(prev) // 2, 6) + 1):
            if prev[-period] == pair and prev[-2 * period : -period] == prev[-period:]:
                return f"检测到长度为 {period} 的重复操作，请更换策略"
        if prev.count(pair) >= 3:
            return "同一页面和操作组合反复出现，已阻止再次执行"
        return None

    def _facts(self, note: str, obs: Observation) -> None:
        if obs.channels == ["vision"]:
            # A note may be a useful transcription, but consulting DOM text to
            # confirm a guessed answer would leak a hidden channel into the next turn.
            if note and note not in self.visual_notes:
                self.visual_notes.append(note)
            return
        # Keep extractive notes only. Facts are still untrusted page data in the prompt.
        source = plain(
            " ".join(
                (
                    obs.title,
                    obs.text,
                    obs.ax,
                    *(el.value for el in obs.elements if not el.sensitive),
                )
            )
        )
        pieces = [plain(p) for p in re.split(r"[\n；;|]", note) if plain(p)]
        grounded = note if pieces and all(p in source for p in pieces) else ""
        self.facts.observe(obs, self.step, grounded)

    def remember(
        self,
        obs: Observation,
        decision: Decision | None,
        outcome: Outcome,
        *,
        replan: str = "",
        allow_field_retry: bool = False,
    ) -> None:
        self.step += 1
        self.panels.observe(obs)
        # Try the example once. A second consecutive failure gets normal
        # perceptual escalation, even if the most recent text looks identical.
        self.retry_field_on = (
            (obs.url, obs.fingerprint)
            if allow_field_retry
            and not self.retry_field_on
            and replan
            and not decision
            and not outcome.ok
            and outcome.code == "invalid_decision"
            and field_retry(self.facts.goal, obs)
            else None
        )
        filled_field = None
        self.time_query = None
        if decision and decision.plan:
            self.plan = decision.plan
        if decision:
            self._facts(decision.note, obs)
            action = decision.action
            if outcome.ok and outcome.changed and not outcome.relocated:
                self.time_query = followed_time_link(self.facts.goal, obs, action)
            el = obs.element(action.target) if action.tool != Tool.TAB else None
            target = el.name if el and obs.channels != ["vision"] else str(action.target or "")
            if (
                outcome.ok
                and action.tool == Tool.FILL
                and el
                and not el.sensitive
                and obs.channels != ["vision"]
            ):
                filled_field = (obs.url, el.name)
            description = f"{action.tool.value} {target[:32]} {action.value[:48]}".strip()
            signature = action.signature(obs)
            if outcome.code not in {"loop", "precondition", "not_sent"}:
                # A rejection isn't an execution. Repeated proposals cannot clear the guard.
                pair = (obs.fingerprint, signature)
                self._transitions.append(pair)
                self._last_unchanged = pair if outcome.ok and outcome.changed is False else None
        else:
            signature, description = "", "决策无效"
        if len(self.recent) == self.recent.maxlen:
            oldest = self.recent[0]
            self.compressions += 1
            self._summary["成功" if oldest.ok else "失败"] += 1
            if oldest.page not in self._pages:
                self._pages.append(oldest.page)
        self.recent.append(
            Record(
                self.step,
                obs.title[:32] if obs.channels != ["vision"] else "页面",
                description,
                decision.intent if decision else "",
                outcome.ok,
                outcome.detail[:140],
                obs.fingerprint,
                signature,
                outcome.changed,
                filled_field,
            )
        )
        self.replan = replan

    def summary(self) -> str:
        if not self.compressions:
            return ""
        return (
            f"较早的 {self.compressions} 步已压缩，成功 {self._summary['成功']} 步，"
            f"失败 {self._summary['失败']} 步。访问过 " + "、".join(self._pages)
        )
