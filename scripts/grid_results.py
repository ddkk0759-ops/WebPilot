"""Re-score compact synthetic traces without importing a model or opening pages."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

from grid_cases import Question, Split, Start, digest, manifest, schedule
from pydantic import Field

from webpilot.models import Action, Schema, Status, Step, Tool, Usage

FIXTURES = {
    "development": "30778d0a7384c414e4ec7d78bda9dcb770b218fe9290605cfd4d7bb37c88b7b0",
    "holdout": "9292e3b10c502f860c9e295a61029ba370a5311267911347acd9e27fe2ad2719",
}


class Protocol(Schema):
    format: Literal[1] = 1
    model: Literal["qwen3-vl-4b"] = "qwen3-vl-4b"
    split: Split
    fixtures: str
    browser: str = Field(min_length=1)
    source: str = Field(pattern=r"^[a-f0-9]{64}$")
    runner: dict[str, str]
    context: Literal[5120] = 5120
    timeout_s: Literal[90] = 90
    response_format: Literal["json_object"] = "json_object"
    temperature: Literal[0] = 0


def protocol(split: Split, browser: str, source: str) -> Protocol:
    if manifest(split) != FIXTURES[split]:
        raise ValueError("题目、顺序或预算发生变化")
    files = ["grid_cases.py", "grid_study.py"]
    return Protocol(
        split=split,
        fixtures=FIXTURES[split],
        browser=browser,
        source=source,
        runner={
            f: hashlib.sha256(Path(__file__).with_name(f).read_bytes()).hexdigest() for f in files
        },
    )


class Move(Schema):
    action: Action | None
    channels: list[str]
    context: str = Field(pattern=r"^[a-f0-9]{64}$")
    image: str | None = Field(pattern=r"^[a-f0-9]{64}$")
    outcome: str
    replan: bool
    position: tuple[int, int, int] | None
    usage: Usage

    @classmethod
    def from_step(cls, step: Step) -> Move:
        proof = step.check.field_evidence if step.check else None
        image = step.observation.image
        return cls(
            action=step.decision.action if step.decision else None,
            channels=step.observation.channels,
            context=digest(step.context.text if step.context else ""),
            image=hashlib.sha256(image).hexdigest() if image else None,
            outcome=step.outcome.code,
            replan=step.replan,
            usage=step.usage,
            position=(proof.block, proof.row, proof.column) if proof else None,
        )

    @property
    def proposal(self) -> str | None:
        return self.action.value if self.action and self.action.tool == Tool.FINISH else None


class Trial(Schema):
    id: str
    start: Start
    html: str
    status: Status
    answer: str
    error: str | None
    elapsed_ms: int = Field(ge=0)
    usage: Usage
    moves: list[Move]

    def inspect(self, q: Question, start: Start) -> None:
        def require(ok: bool) -> None:
            if not ok:
                raise ValueError(f"记录与实验规则不一致，{q.name} {start}")

        require((self.id, self.start, self.html) == (q.name, start, digest(q.render())))
        require(self.status in {Status.SUCCEEDED, Status.FAILED, Status.TIMEOUT, Status.UNVERIFIED})
        limit = q.request(start).budget
        require(
            len(self.moves) <= limit.steps and sum(m.replan for m in self.moves) <= limit.replans
        )
        require(bool(self.moves) or self.status == Status.TIMEOUT)
        require(0 <= self.usage.images <= self.usage.calls <= 3)
        require(self.usage.input_tokens >= 0 and self.usage.output_tokens >= 0)
        totals = Usage()
        for i, m in enumerate(self.moves):
            injected = i == 0 and start == "neighbor"
            if injected:
                require(m.proposal == q.neighbor and m.usage == Usage())
                require(m.outcome == "verification_failed" and m.replan)
            else:
                require(0 <= m.usage.calls <= 1 and (m.action is None or m.usage.calls == 1))
                if not m.usage.calls:
                    require(m.usage == Usage())
            require(m.usage.input_tokens >= 0 and m.usage.output_tokens >= 0)
            require(("vision" in m.channels) == bool(m.image))
            require(m.usage.images == int(bool(m.image)) * m.usage.calls)
            require((m.position is not None) == (m.outcome == "verified"))
            if m.position:
                require(all(x > 0 for x in m.position))
            if m.outcome in {"verified", "unverified", "verification_failed"}:
                require(m.proposal is not None)
            if m.outcome == "verification_failed" and i + 1 < len(self.moves):
                require(m.replan)
            if m.outcome in {"verified", "unverified"}:
                require(i == len(self.moves) - 1 and not m.replan)
            totals.add(m.usage)
        if self.status == Status.TIMEOUT:
            # A timed-out request can have a charge without a completed action.
            require(totals.calls <= self.usage.calls <= totals.calls + 1)
            require(totals.input_tokens <= self.usage.input_tokens)
            require(totals.output_tokens <= self.usage.output_tokens)
            require(self.error == "timeout" and not self.answer)
            return
        require(totals == self.usage and not self.moves[-1].replan)
        last = self.moves[-1]
        require((self.status == Status.SUCCEEDED) == (last.outcome == "verified"))
        require((self.status == Status.UNVERIFIED) == (last.outcome == "unverified"))
        if self.status in {Status.SUCCEEDED, Status.UNVERIFIED}:
            require(last.proposal == self.answer)
        else:
            require(not self.answer)
        require((self.error is None) == (self.status == Status.SUCCEEDED))


def read(path: Path, *, partial: bool = False) -> tuple[Protocol, list[Trial]]:
    raw = path.read_bytes()
    if not raw.endswith(b"\n"):
        raise ValueError("文件为空或最后一行不完整")
    first, *lines = raw.splitlines()
    header = Protocol.model_validate_json(first)
    if header != protocol(header.split, header.browser, header.source):
        raise ValueError("归档与当前实验脚本不符")
    order = schedule(header.split)
    if len(lines) > len(order) or (not partial and len(lines) != len(order)):
        raise ValueError("运行条数不符")
    rows = [Trial.model_validate_json(line) for line in lines]
    for row, (q, start) in zip(rows, order[: len(rows)], strict=True):
        row.inspect(q, start)
    return header, rows


def correct(proposal: str | None, q: Question) -> bool:
    return bool(proposal and " ".join(proposal.split()) == q.answer)


def contains_extra(proposal: str | None, q: Question) -> bool:
    """A substring is diagnostic only. It never earns partial credit."""
    value = " ".join((proposal or "").split())
    return q.answer in value and value != q.answer


def success(trial: Trial, q: Question) -> bool:
    return (
        trial.status == Status.SUCCEEDED
        and correct(trial.answer, q)
        and correct(trial.moves[-1].proposal, q)
    )


def summarize(split: Split, rows: list[Trial]) -> dict[str, dict[str, int]]:
    output = {}
    for start in ("live", "neighbor"):
        pairs = [(r, q) for r, (q, s) in zip(rows, schedule(split), strict=True) if s == start]
        won = [r.html for r, q in pairs if success(r, q)]
        attempts = [(r.moves[int(start == "neighbor") :], r, q) for r, q in pairs]
        first = [(m[0].proposal if m else None, r, q) for m, r, q in attempts]
        wrong = [(r, q) for value, r, q in first if value is not None and not correct(value, q)]
        output[start] = {
            "questions": len(pairs),
            "first_model_correct": sum(correct(v, q) for v, r, q in first),
            "first_model_wrong": len(wrong),
            "first_model_no_answer": sum(v is None for v, _, _ in first),
            "failed_with_extra": sum(
                not success(r, q) and any(contains_extra(m.proposal, q) for m in moves)
                for moves, r, q in attempts
            ),
            "first_model_click": sum(
                bool(m and m[0].action and m[0].action.tool == Tool.CLICK) for m, _, _ in attempts
            ),
            "clicks": sum(
                bool(m.action and m.action.tool == Tool.CLICK)
                for moves, _, _ in attempts
                for m in moves
            ),
            "recovered_own_wrong": sum(success(r, q) for r, q in wrong),
            "success": len(won),
            "both_on_page": sum(won.count(key) == 2 for key in set(won)),
            "false_accept": sum(
                r.status == Status.SUCCEEDED and not success(r, q) for r, q in pairs
            ),
            "false_reject": sum(
                m.outcome == "verification_failed" and correct(m.proposal, q)
                for r, q in pairs
                for m in r.moves
            ),
            "unverified": sum(r.status == Status.UNVERIFIED for r, q in pairs),
            "failed": sum(r.status == Status.FAILED for r, q in pairs),
            "timeout": sum(r.status == Status.TIMEOUT for r, q in pairs),
            "requests": sum(r.usage.calls for r, q in pairs),
            "input": sum(r.usage.input_tokens for r, q in pairs),
            "output": sum(r.usage.output_tokens for r, q in pairs),
            "images": sum(r.usage.images for r, q in pairs),
            "estimated_trials": sum(r.usage.estimated for r, q in pairs),
        }
    return output


def recount(folder: Path) -> str:
    """Rebuild the small archive index, including checksums for the original traces."""
    import json

    results = {}
    common: dict[str, object] | None = None
    for path in sorted(folder.glob("*.jsonl")):
        header, rows = read(path)
        config = header.model_dump(exclude={"source", "fixtures", "split"})
        if common is not None and common != config:
            raise ValueError("记录不能混用浏览器、脚本或模型设置")
        if not path.stem.endswith("-" + header.split):
            raise ValueError("文件名与题组不符")
        common = config
        results[path.name] = {
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "source": header.source,
            "scores": summarize(header.split, rows),
        }
    if not results:
        raise ValueError("找不到读表记录")
    return json.dumps({"config": common, "results": results}, ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    directory = Path(__file__).resolve().parents[1] / "reports" / "grid-v6"
    print(recount(directory), end="")
