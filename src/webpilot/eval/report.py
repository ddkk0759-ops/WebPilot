"""Reproducible per-trial records and descriptive aggregates for paired runs."""

from __future__ import annotations

import csv
import io
import math
from datetime import datetime
from pathlib import Path
from statistics import fmean
from typing import Literal

from pydantic import Field, model_validator

from webpilot.agent.loop import Events
from webpilot.eval.miniwob import BENCH_TASKS, TASKS
from webpilot.lab.scenarios import SCENARIOS
from webpilot.models import (
    ActionEffect,
    Budget,
    Metrics,
    Mode,
    Policy,
    RunResult,
    Schema,
    Status,
    Step,
    Usage,
)

Suite = Literal["lab", "miniwob"]


class Experiment(Schema):
    suite: Suite
    policy: Policy
    modes: tuple[Mode, ...] = (Mode.DOM, Mode.AX, Mode.AUTO, Mode.FUSION)
    seeds: tuple[int, ...] = (42,)
    cases: tuple[str, ...] = ()
    budget: Budget = Field(default_factory=Budget)
    reuse_navigation: bool = Field(default=False, exclude_if=lambda value: not value)
    finish_from_receipt: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def valid_grid(self) -> Experiment:
        allowed = tuple(SCENARIOS) if self.suite == "lab" else BENCH_TASKS
        self.cases = self.cases or (allowed if self.suite == "lab" else TASKS)
        if self.policy == Policy.LOCAL and Mode.VISION in self.modes:
            raise ValueError("纯视觉模式不支持本地规则基线")
        if self.reuse_navigation and (
            self.suite != "lab" or self.policy != Policy.MODEL or self.modes != (Mode.AUTO,)
        ):
            raise ValueError("复用导航的对照实验需要 --suite lab --policy model --modes auto")
        if self.finish_from_receipt and (
            self.suite != "lab" or self.policy != Policy.MODEL or self.modes != (Mode.AUTO,)
        ):
            raise ValueError("回执整理实验需要 --suite lab --policy model --modes auto")
        for items in (self.modes, self.seeds, self.cases):
            if not items or len(items) != len(set(items)):
                raise ValueError("模式、种子和任务列表必须非空且无重复项")
        if not set(self.cases).issubset(allowed) or any(s < 0 or s > 2**31 - 1 for s in self.seeds):
            raise ValueError("实验任务名或种子无效")
        return self

    def grid(self) -> list[tuple[int, str, Mode]]:
        # Rotate presentation order to distribute warmup and cache effects across modes.
        result = []
        for i, seed in enumerate(self.seeds):
            for j, case in enumerate(self.cases):
                shift = (i + j) % len(self.modes)
                for mode in self.modes[shift:] + self.modes[:shift]:
                    result.append((seed, case, mode))
        return result


class Manifest(Schema):
    schema_version: int = 1
    experiment: Experiment
    runtime: dict[str, str]
    fingerprint: str


class TraceEntry(Schema):
    index: int
    title: str
    channels: list[str]
    routing: str
    intent: str
    tool: str
    element: str
    value: str
    outcome: str
    detail: str
    adapted: str
    elapsed_ms: int
    observe_ms: int
    plan_ms: int
    execute_ms: int
    tokens: int
    effect: ActionEffect | None = Field(default=None, exclude_if=lambda value: value is None)
    reused: bool = Field(default=False, exclude_if=lambda value: not value)
    evidence_stop: bool = Field(default=False, exclude_if=lambda value: not value)
    receipt_answer: bool = Field(default=False, exclude_if=lambda value: not value)
    usage: Usage | None = Field(default=None, exclude_if=lambda value: value is None)


class TraceCollector(Events):
    def __init__(self, *, record_usage: bool = False) -> None:
        self.trace: list[TraceEntry] = []
        self.record_usage = record_usage

    async def completed(self, step: Step, metrics: Metrics) -> None:
        obs = step.observation
        decision = step.decision
        action = decision.action if decision else None
        el = obs.element(action.target) if action and action.tool != "tab" else None
        element = el.name if el else str(action.target or "") if action else ""
        if el and el.role == "textbox" and obs.url.startswith("miniwob://"):
            element = f"[{el.id}] {el.name or '无标签文本框'}"
            if el.context:
                element += f"（{el.context}）"
        self.trace.append(
            TraceEntry(
                index=step.index,
                title=obs.title,
                channels=obs.channels,
                routing=obs.rationale,
                intent=decision.intent if decision else "",
                tool=action.tool.value if action else "",
                element=element,
                value=action.value if action else "",
                outcome=step.outcome.code,
                detail=step.outcome.detail,
                effect=step.outcome.effect,
                reused=bool(decision and decision.reused),
                evidence_stop=bool(decision and decision.evidence_stop),
                receipt_answer=bool(decision and decision.receipt_answer),
                usage=step.usage if self.record_usage else None,
                adapted=decision.adaptation if decision else "",
                elapsed_ms=step.elapsed_ms,
                observe_ms=step.observe_ms,
                plan_ms=step.plan_ms,
                execute_ms=step.execute_ms,
                tokens=step.usage.tokens,
            )
        )


class Trial(Schema):
    seed: int
    case: str
    mode: Mode
    result: RunResult
    trace: list[TraceEntry]

    @property
    def key(self) -> tuple[int, str, Mode]:
        return self.seed, self.case, self.mode

    def verify_receipt_usage(self, plan: Experiment) -> None:
        metrics = self.result.metrics
        if sum(step.receipt_answer for step in self.trace) != metrics.receipt_answers:
            raise ValueError("回执整理次数与逐步记录不符")
        if not plan.finish_from_receipt:
            if metrics.receipt_answers:
                raise ValueError("未启用回执整理却记录了本机答案")
            if not any(step.usage for step in self.trace):
                return  # Historical snapshots only recorded the step token total.
        if (
            self.result.engine != "playwright"
            or self.case not in SCENARIOS
            or len(self.trace) != metrics.steps
            or self.result.goal != SCENARIOS[self.case].goal
        ):
            raise ValueError("回执实验与任务、环境或步数不一致")
        totals = Usage()
        for i, step in enumerate(self.trace):
            usage = step.usage
            if (
                not usage
                or i + 1 != step.index
                or step.tokens != usage.tokens
                or min(usage.calls, usage.images, usage.input_tokens, usage.output_tokens) < 0
            ):
                raise ValueError("回执实验缺少一致的逐步模型用量")
            totals.add(usage)
            if not step.receipt_answer:
                continue
            previous = self.trace[i - 1] if i else None
            effect = previous.effect if previous else None
            if (
                not previous
                or previous.outcome != "ok"
                or step.channels != ["dom", "ax"]
                or step.tool != "finish"
                or step.reused
                or step.evidence_stop
                or step.effect
                or usage != Usage()
                or step.outcome not in {"verified", "verification_failed", "unverified"}
                or not step.value
                or (
                    step.outcome == "verified"
                    and (step.value != self.result.answer or i + 1 != len(self.trace))
                )
                or (
                    self.case in {"coupon", "booking"}
                    and (
                        not effect
                        or effect.status != "confirmed"
                        or effect.interruption
                        or effect.operation != ("redeem" if self.case == "coupon" else "reserve")
                    )
                )
                or (
                    self.case not in {"coupon", "booking"}
                    and (
                        effect or previous.tool not in {"click", "press"} or self.case == "compare"
                    )
                )
            ):
                raise ValueError("回执整理缺少相邻操作、核验或零调用记录")
        for field in ("calls", "images", "input_tokens", "output_tokens"):
            actual, total = getattr(totals, field), getattr(metrics.usage, field)
            if actual > total or (self.success and actual != total):
                raise ValueError("回执实验模型总用量与逐步记录不一致")

    @property
    def success(self) -> bool:
        check = self.result.check
        return (
            self.result.status == Status.SUCCEEDED
            and check is not None
            and check.passed
            and check.independent
        )

    def evidence_fields(self) -> dict[str, int | bool | None]:
        check = self.result.check
        assessment = check.assessment if check else None
        effects = [s.effect for s in self.trace if s.effect]
        return {
            "navigation_reuses": self.result.metrics.navigation_reuses,
            "writes_confirmed": sum(e.status == "confirmed" for e in effects),
            "writes_prevented": sum(e.status == "prevented" for e in effects),
            "writes_reconciled": sum(
                bool(e.interruption) and e.status == "confirmed" for e in effects
            ),
            "writes_unknown": sum(e.status == "unknown" for e in effects),
            "commits": assessment.commits
            if assessment and assessment.effects is not None
            else None,
            "stop_supported": bool(assessment.stop_reason) if assessment else None,
            "state_ok": assessment.state if assessment else None,
            "order_ok": assessment.order if assessment else None,
            "effects_ok": assessment.effects if assessment else None,
            "answer_ok": assessment.answer if assessment else None,
        }


class Summary(Schema):
    mode: Mode
    total: int
    passed: int
    success_rate: float
    mean_steps: float
    mean_actions: float
    success_steps: float | None
    mean_ms: float
    p50_ms: int
    p95_ms: int
    replans: int
    loops: int
    relocations: int
    compressions: int
    vision_steps: int
    steps: int
    model_calls: int
    images: int
    input_tokens: int
    output_tokens: int
    mean_tokens: float
    estimated: bool
    total_cost_usd: float | None
    mean_cost_usd: float | None
    failures: dict[str, int]


def summarize(mode: Mode, trials: list[Trial]) -> Summary:
    group = [t for t in trials if t.mode == mode]
    if not group:
        raise ValueError("该模式没有试验记录")
    metrics = [t.result.metrics for t in group]
    successes = [t.result.metrics for t in group if t.success]
    latencies = sorted(m.elapsed_ms for m in metrics)
    counts: dict[str, int] = {}
    for trial in group:
        if not trial.success:
            key = trial.result.error_code or trial.result.status.value
            counts[key] = counts.get(key, 0) + 1
    costs = [m.usage.cost_usd for m in metrics]
    cost = None if None in costs else round(sum(c for c in costs if c is not None), 10)
    n = len(group)
    return Summary(
        mode=mode,
        total=n,
        passed=len(successes),
        success_rate=round(len(successes) / n, 6),
        mean_steps=round(fmean(m.steps for m in metrics), 3),
        mean_actions=round(fmean(m.actions for m in metrics), 3),
        success_steps=round(fmean(m.steps for m in successes), 3) if successes else None,
        mean_ms=round(fmean(latencies), 2),
        p50_ms=latencies[math.ceil(n * 0.50) - 1],
        p95_ms=latencies[math.ceil(n * 0.95) - 1],
        replans=sum(m.replans for m in metrics),
        loops=sum(m.loops for m in metrics),
        relocations=sum(m.relocations for m in metrics),
        compressions=sum(m.compressions for m in metrics),
        vision_steps=sum(m.vision_steps for m in metrics),
        steps=sum(m.steps for m in metrics),
        model_calls=sum(m.usage.calls for m in metrics),
        images=sum(m.usage.images for m in metrics),
        input_tokens=sum(m.usage.input_tokens for m in metrics),
        output_tokens=sum(m.usage.output_tokens for m in metrics),
        mean_tokens=round(fmean(m.usage.tokens for m in metrics), 2),
        estimated=any(m.usage.estimated for m in metrics),
        total_cost_usd=cost,
        mean_cost_usd=round(cost / n, 10) if cost is not None else None,
        failures=counts,
    )


class Report(Schema):
    manifest: Manifest
    finished_at: datetime
    summaries: list[Summary]
    trials: list[Trial]

    @model_validator(mode="after")
    def verify_grid(self) -> Report:
        plan = self.manifest.experiment
        if [t.key for t in self.trials] != plan.grid():
            raise ValueError("试验记录不完整或有重复")
        for trial in self.trials:
            trial.verify_receipt_usage(plan)
            if sum(step.reused for step in trial.trace) != trial.result.metrics.navigation_reuses:
                raise ValueError("导航复用次数与逐步记录不符")
            for i, step in enumerate(trial.trace):
                if not step.reused:
                    continue
                previous = trial.trace[i - 1].effect if i else None
                if (
                    not plan.reuse_navigation
                    or not previous
                    or previous.operation != "bag_add"
                    or previous.status != "confirmed"
                    or previous.interruption
                    or step.tokens
                    or step.tool != "click"
                    or step.effect
                ):
                    raise ValueError("导航复用缺少一致的写入回执或用量记录")
        expected = [summarize(m, self.trials) for m in plan.modes]
        if self.summaries != expected:
            raise ValueError("汇总与原始记录不匹配")
        return self

    @property
    def has_receipts(self) -> bool:
        return self.manifest.experiment.reuse_navigation or any(
            (t.result.check and t.result.check.assessment) or any(s.effect for s in t.trace)
            for t in self.trials
        )

    def markdown(self) -> str:
        exp = self.manifest.experiment
        suite = "栖野动态商城" if exp.suite == "lab" else "BrowserGym / MiniWoB++ 子集"
        policy = (
            "本地规则" if exp.policy == Policy.LOCAL else self.manifest.runtime.get("model", "模型")
        )
        lines = [
            f"# WebPilot · {suite} · {policy}",
            "",
            f"完成于 {self.finished_at.isoformat(timespec='seconds')}。共 {len(self.trials)} 次独立运行，"
            f"覆盖 {len(exp.cases)} 个任务。随机种子为 {', '.join(map(str, exp.seeds))}。",
            "",
            "| 感知模式 | 通过 | 成功率 | 平均决策步数 | 成功任务步数 | 平均耗时 | P95 耗时 | 图像输入 | 平均 Token | 总 API 费用 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for s in self.summaries:
            fees = f"${s.total_cost_usd:.6f}" if s.total_cost_usd is not None else "未配置"
            steps = f"{s.success_steps:.2f}" if s.success_steps is not None else "—"
            lines.append(
                f"| {s.mode} | {s.passed}/{s.total} | {s.success_rate:.1%} | {s.mean_steps:.2f} | "
                f"{steps} | {s.mean_ms / 1000:.2f} s | {s.p95_ms / 1000:.2f} s | {s.images} | "
                f"{s.mean_tokens:.0f}{' *' if s.estimated else ''} | {fees} |"
            )
        lines.extend(
            [
                "",
                "## 分任务成绩",
                "",
                "| 任务 | " + " | ".join(exp.modes) + " |",
                "|---|" + "---:|" * len(exp.modes),
            ]
        )
        for case in exp.cases:
            cells = []
            for mode in exp.modes:
                trials = [t for t in self.trials if t.case == case and t.mode == mode]
                cells.append(f"{sum(t.success for t in trials)}/{len(trials)}")
            lines.append(f"| {case} | " + " | ".join(cells) + " |")
        lines.extend(
            [
                "",
                "## 统计口径",
                "",
                "- 只把独立核验通过的任务记为成功。失败、超时和主动停止均计入分母。",
                "- 平均决策步数含终止决策和重试。每组使用相同任务和种子，轮换模式顺序，单并发运行。",
                "- 延迟按单任务计，含页面加载、模型推理与核验。商城复用浏览器进程，MiniWoB 每轮新建进程，跨套件延迟不宜直接对比。",
                "- P95 采用最近秩法。图像输入只统计模型请求，不含回放帧。带 * 的 Token 含估算值。",
                "- 费用仅含已配置单价下的模型 API 估算。本机推理未计硬件和电费。本地规则不调用模型。",
                "- 结果仅适用于当前任务、种子和机器。逐步动作、核验依据与环境版本详见同目录 report.json。",
            ]
        )
        if self.has_receipts:
            lines.extend(
                [
                    "",
                    "## 写入回执与导航",
                    "",
                    "| 模式 | 已确认写入 | 其中中断后确认 | 已拦截 | 未核实 | 复用导航 | 模型调用 |",
                    "|---|---:|---:|---:|---:|---:|---:|",
                ]
            )
            for s in self.summaries:
                rows = [t.evidence_fields() for t in self.trials if t.mode == s.mode]
                counts = [
                    sum(int(row[key] or 0) for row in rows)
                    for key in (
                        "writes_confirmed",
                        "writes_reconciled",
                        "writes_prevented",
                        "writes_unknown",
                        "navigation_reuses",
                    )
                ]
                lines.append(
                    f"| {s.mode} | " + " | ".join(map(str, counts)) + f" | {s.model_calls} |"
                )
            lines.extend(
                [
                    "",
                    "写入次数按执行端的业务回执统计，已拦截只含进入写入保护的动作。"
                    "复用导航只打开购物袋，该步不调用模型。独立验收的写入次数、终态、顺序、副作用和回答见 runs.csv，未取得证据的字段留空。",
                ]
            )
        if exp.finish_from_receipt:
            count = sum(t.result.metrics.receipt_answers for t in self.trials)
            passed = sum(
                step.receipt_answer and step.outcome == "verified"
                for trial in self.trials
                for step in trial.trace
            )
            lines.extend(
                [
                    "",
                    f"启用回执整理。本机根据重读的页面整理了 {count} 次答案，其中 {passed} 次通过独立核验。整理步骤不调用模型，其他步骤仍按实际用量计入。",
                ]
            )
        failures = [t for t in self.trials if not t.success]
        if failures:
            lines.extend(["", "## 未通过的运行", ""])
            for item in failures:
                reason = item.result.reason.replace("\n", " ")[:180]
                lines.append(f"- {item.case} · {item.mode} · seed {item.seed} — {reason}")
        return "\n".join(lines) + "\n"

    def csv_text(self) -> str:
        dest = io.StringIO(newline="")
        writer = csv.writer(dest)
        fields = list(self.trials[0].evidence_fields()) if self.has_receipts else []
        if self.manifest.experiment.finish_from_receipt:
            fields.append("receipt_answers")
        writer.writerow(
            [
                "case",
                "seed",
                "mode",
                "status",
                "success",
                "steps",
                "actions",
                "elapsed_ms",
                "replans",
                "loops",
                "relocations",
                "compressions",
                "vision_steps",
                "calls",
                "images",
                "input_tokens",
                "output_tokens",
                "estimated",
                "cost_usd",
                "error_code",
                *fields,
            ]
        )
        for t in self.trials:
            r = t.result
            m = r.metrics
            u = m.usage
            evidence = t.evidence_fields() if fields else {}
            if self.manifest.experiment.finish_from_receipt:
                evidence["receipt_answers"] = m.receipt_answers
            writer.writerow(
                [
                    t.case,
                    t.seed,
                    t.mode,
                    r.status,
                    int(t.success),
                    m.steps,
                    m.actions,
                    m.elapsed_ms,
                    m.replans,
                    m.loops,
                    m.relocations,
                    m.compressions,
                    m.vision_steps,
                    u.calls,
                    u.images,
                    u.input_tokens,
                    u.output_tokens,
                    u.estimated,
                    u.cost_usd,
                    r.error_code,
                    *(evidence[k] for k in fields),
                ]
            )
        return dest.getvalue()

    def write(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "runs.csv").write_text(self.csv_text(), encoding="utf-8-sig", newline="")
        (directory / "README.md").write_text(self.markdown(), encoding="utf-8")
        temp = directory / "report.json.tmp"
        temp.write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8")
        temp.replace(directory / "report.json")
