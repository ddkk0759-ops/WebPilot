"""One policy call produces at most one typed, independently executed action."""

from typing import Protocol, runtime_checkable

from webpilot.agent.context import Turn
from webpilot.models import Decision, Usage


class PlannerError(Exception):
    def __init__(self, code: str, detail: str, *, retryable: bool = False) -> None:
        super().__init__(detail)
        self.code = code
        self.retryable = retryable


class Planner(Protocol):
    usage: Usage

    async def decide(self, turn: Turn) -> Decision: ...


@runtime_checkable
class ContextAdapter(Protocol):
    """Optional, policy-specific input budgeting before a decision is logged."""

    def fit_context(self, turn: Turn, char_limit: int) -> tuple[Turn, int]: ...
