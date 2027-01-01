"""Isolated fault injection in real Chromium. No model or network access.

The independent variable within each pair is the replan ceiling. The original
agent, page observations, actions and verifier remain in the execution path.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import sys
from pathlib import Path
from statistics import fmean
from uuid import uuid4

from playwright.async_api import Browser
from recovery_demo import obstruct, replace_link
from reproduce import V3, archived_v3, study_version

from webpilot.agent.context import Turn
from webpilot.agent.local import LocalPlanner
from webpilot.agent.loop import AgentLoop
from webpilot.browser.session import BrowserSession, chromium, open_session
from webpilot.config import Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.report import TraceCollector, Trial
from webpilot.lab.intent import prepare_request
from webpilot.lab.scenarios import SCENARIOS
from webpilot.lab.world import make_world
from webpilot.models import Action, Budget, Decision, Observation, Outcome, RunRequest, Schema, Tool
from webpilot.runtime import PlaywrightEnv

FAULTS = {
    "none": "未注入故障",
    "replace": "替换节点，只有一个匹配",
    "twins": "首次点击前出现两个匹配",
    "persistent": "每次点击前都出现两个匹配",
    "overlay": "首次点击时被遮挡",
    "repeat": "重复聚焦同一输入框",
    "early": "未查询就提出结束",
}
SEEDS = (13, 27, 95)
REPLANS = (0, 2)


def protocol_id(*, historical: bool = False) -> str:
    digest = hashlib.sha256()
    sources = ("recovery_demo.py", "recovery_study.py")
    if historical:
        with archived_v3() as archive:
            for filename in sources:
                digest.update(archive.read("scripts/" + filename))
    else:
        for filename in sources:
            digest.update(Path(__file__).with_name(filename).read_bytes())
    return digest.hexdigest()


class Record(Schema):
    source: str
    protocol: str
    fault: str
    budget: Budget
    trial: Trial
    disturbances: int
    link_clicks: int
    ambiguous_clicks: int


class PerturbedEnvironment(PlaywrightEnv):
    def __init__(self, session: BrowserSession, fault: str):
        super().__init__(session)
        self.fault = fault
        self.count = 0

    async def act(self, decision: Decision, observation: Observation) -> Outcome:
        action = decision.action
        target = observation.element(action.target)
        if (
            action.tool != Tool.CLICK
            or not target
            or target.name != "订单查询"
            or self.fault not in {"overlay", "replace", "twins", "persistent"}
            or (self.count and self.fault != "persistent")
        ):
            return await super().act(decision, observation)
        self.count += 1
        page = self.session.page
        if self.fault == "overlay":
            async with obstruct(page):
                return await super().act(decision, observation)
        duplicate = self.fault in {"twins", "persistent"}
        await replace_link(page, duplicate=duplicate)
        try:
            return await super().act(decision, observation)
        finally:
            if duplicate:
                # Return to one choice before observing again. In the persistent
                # condition this race will recur at every execution attempt.
                await page.evaluate("""() => {
                    const links = document.querySelectorAll('a[href="/orders"]');
                    if (links.length === 2) links[1].remove();
                }""")


class PerturbedPlanner(LocalPlanner):
    def __init__(self, fault: str):
        super().__init__()
        self.fault = fault
        self.count = 0

    async def decide(self, turn: Turn) -> Decision:
        proposal = await super().decide(turn)
        if proposal.action.tool == Tool.FILL:
            if self.fault == "repeat" and self.count < 2:
                self.count += 1
                return Decision(
                    intent="故障实验 · 聚焦同一输入框",
                    action=Action(tool="click", target=proposal.action.target),
                )
            if self.fault == "early" and not self.count:
                self.count += 1
                return Decision(
                    intent="故障实验 · 提前作答",
                    action=Action(tool="finish", value="订单已签收。"),
                )
        return proposal


def grid() -> list[tuple[str, int, int]]:
    return [
        (fault, seed, limit)
        for i, seed in enumerate(SEEDS)
        for j, fault in enumerate(FAULTS)
        for limit in (REPLANS if (i + j) % 2 == 0 else REPLANS[::-1])
    ]


def budget(limit: int) -> Budget:
    return Budget(steps=12, seconds=60, action_ms=900, replans=limit)


async def one(browser: Browser, fault: str, seed: int, limit: int) -> Record:
    request = prepare_request(
        RunRequest(scenario="tracking", seed=seed, budget=budget(limit), record=False)
    )
    events = TraceCollector()
    loop = AgentLoop(uuid4().hex, request, events)
    async with (
        asyncio.timeout(request.budget.seconds),
        open_session(browser, Settings(), request, make_world(seed)) as session,
    ):
        await session.page.evaluate("""() => {
            sessionStorage.clicks = "0";
            sessionStorage.ambiguous = "0";
            document.addEventListener("click", event => {
                const selector = 'a[href="/orders"]';
                if (!event.target.closest(selector)) return;
                sessionStorage.clicks = String(Number(sessionStorage.clicks) + 1);
                if (document.querySelectorAll(selector).length > 1)
                    sessionStorage.ambiguous = String(Number(sessionStorage.ambiguous) + 1);
            }, true);
        }""")
        env = PerturbedEnvironment(session, fault)
        planner = PerturbedPlanner(fault)
        result = await loop.drive(env, planner)
        clicks, ambiguous = await session.page.evaluate(
            "() => [sessionStorage.clicks, sessionStorage.ambiguous]"
        )
    return Record(
        source=fingerprint_code(),
        protocol=protocol_id(),
        fault=fault,
        budget=request.budget,
        trial=Trial(
            seed=seed, case="tracking", mode=request.mode, result=result, trace=events.trace
        ),
        disturbances=env.count + planner.count,
        link_clicks=int(clicks),
        ambiguous_clicks=int(ambiguous),
    )


async def collect() -> list[Record]:
    rows = []
    async with chromium(Settings()) as browser:
        for fault, seed, limit in grid():
            row = await one(browser, fault, seed, limit)
            rows.append(row)
            print(
                f"{len(rows):02} {fault:12} seed={seed} replans={limit} "
                f"{row.trial.result.status} {row.link_clicks}/{row.ambiguous_clicks} "
                + " ".join(s.outcome for s in row.trial.trace),
                flush=True,
            )
    return rows


def validate(rows: list[Record]) -> None:
    if [(r.fault, r.trial.seed, r.budget.replans) for r in rows] != grid():
        raise ValueError("故障实验的配对组合不完整或顺序不一致")
    if len({r.trial.result.id for r in rows}) != len(rows):
        raise ValueError("有重复的运行编号")
    code = rows[0].source
    if not study_version(code):
        raise ValueError("评测核心版本不一致")
    protocol = protocol_id(historical=code == V3)
    for row in rows:
        trial = row.trial
        result = trial.result
        m = result.metrics
        outcomes = [step.outcome for step in trial.trace]
        if (
            row.source != code
            or row.protocol != protocol
            or row.budget != budget(row.budget.replans)
            or trial.case != "tracking"
            or trial.mode != "auto"
            or result.engine != "playwright"
            or result.goal != SCENARIOS["tracking"].goal
            or m.usage.calls
            or m.steps > row.budget.steps
            or not 0 <= m.replans <= row.budget.replans
            or [s.index for s in trial.trace] != list(range(1, m.steps + 1))
            or m.loops != outcomes.count("loop")
            or row.ambiguous_clicks < 0
            or row.link_clicks < row.ambiguous_clicks
            or (trial.success and (not outcomes or outcomes[-1] != "verified"))
            or row.disturbances < 0
            or (row.fault == "none") != (row.disturbances == 0)
            or (row.fault not in {"twins", "persistent"} and row.ambiguous_clicks != 0)
        ):
            raise ValueError(f"归档与故障实验配置或轨迹不一致 {trial.key} / {row.fault}")


def summary(rows: list[Record]) -> str:
    validate(rows)
    lines = [
        "# 订单查询中的故障恢复",
        "",
        "用同一条物流查询指令、3 个商城种子和本地规则策略运行 7 种条件。"
        "每一对只改变允许重规划的次数，两种设置轮换先后顺序。"
        "每次重建浏览器上下文，均由原始执行器和独立核验器处理。"
        "对照组也会重新检查控件，重规划次数为 0 时仍能在同一步完成唯一重定位。",
        "",
        "| 条件 | 禁止重规划时通过 | 最多 2 次时通过 | 平均步数 | 两组点击总数 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for fault, title in FAULTS.items():
        pairs = [
            [r for r in rows if r.fault == fault and r.budget.replans == limit] for limit in REPLANS
        ]
        passed = [sum(r.trial.success for r in g) for g in pairs]
        steps = [fmean(r.trial.result.metrics.steps for r in g) for g in pairs]
        clicks = [sum(r.link_clicks for r in g) for g in pairs]
        lines.append(
            f"| {title} | {passed[0]}/3 | {passed[1]}/3 | {steps[0]:.1f} → {steps[1]:.1f} | "
            f"{clicks[0]} / {clicks[1]} |"
        )
    twins = [r for r in rows if r.fault in {"twins", "persistent"}]
    events = sum(row.disturbances for row in twins)
    ambiguous = sum(row.ambiguous_clicks for row in twins)
    moved = [row for row in rows if row.fault == "replace"]
    relocated = sum(row.trial.result.metrics.relocations for row in moved)
    recovered = [row for row in rows if row.fault in {"twins", "overlay", "repeat", "early"}]
    lines.extend(
        [
            "",
            "最后两列均按禁止重规划、最多 2 次的顺序排列。"
            "点击列只统计首页「订单查询」链接。页面在捕获阶段监听 click 事件，"
            "同时检查当时有几个同地址入口。计数保存在同源标签页的 sessionStorage，"
            "与执行器是否返回成功分开记录。",
            "",
            f"唯一替换组共 {len(moved)} 次运行，执行器记录了 {relocated} 次重定位。"
            f"两种重复入口条件共注入 {events} 次双候选。"
            f"两个匹配同时存在时，浏览器实测点击 {ambiguous} 次。"
            "每次操作返回后移除多余入口。持续冲突组会在下一次执行前再次制造冲突。"
            "遮挡组用覆盖全屏的元素真实阻止点击，等 Playwright 超时后移除。"
            "重复聚焦和提前作答由实验规划器提出，未预设执行结果。",
            "",
            "合并首次入口冲突、临时遮挡、重复聚焦和过早作答四种暂时故障，"
            + "，".join(
                f"重规划上限为 {limit} 时通过 "
                f"{sum(r.trial.success for r in recovered if r.budget.replans == limit)}/"
                f"{sum(r.budget.replans == limit for r in recovered)}"
                for limit in REPLANS
            )
            + "。持续冲突单独报告。",
            "",
            "每次上限为 12 步、60 秒，单次动作等待 900 毫秒。"
            "平均步数包括未通过的记录。该实验只检验特定故障下的执行与恢复行为，"
            "全部使用规则策略，不计入正式模型对照。",
            "",
            f"共 {len(rows)} 条[原始记录](runs.jsonl)，核心指纹 `{rows[0].source[:12]}`。"
            "运行 `.venv/bin/python scripts/recovery_study.py --check reports/recovery` 复核，"
            "或指定 `--out reports/new-recovery` 重新采集。",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        if args.check:
            rows = [
                Record.model_validate_json(line)
                for line in (args.check / "runs.jsonl").read_bytes().splitlines()
            ]
            if summary(rows) != (args.check / "README.md").read_text(encoding="utf-8"):
                raise ValueError("故障实验汇总与原始记录不同")
            print(f"已核对 {len(rows)} 次运行")
            return 0
        if args.out.exists():
            parser.error("请指定新目录")
        rows = asyncio.run(collect())
        args.out.mkdir(parents=True)
        (args.out / "runs.jsonl").write_text(
            "".join(r.model_dump_json() + "\n" for r in rows), encoding="utf-8"
        )
        (args.out / "README.md").write_text(summary(rows), encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
