"""Recheck submitted answers against fresh, same-seed receipts in the offline lab.

A reference receipt does not prove that an old trajectory executed any action.
The audit never modifies the original trajectory, reward or success rate.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import Browser

from webpilot.agent.local import LocalPlanner
from webpilot.agent.loop import AgentLoop
from webpilot.browser.session import chromium, open_session
from webpilot.config import Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.report import Report
from webpilot.lab.intent import EXPECTED, prepare_request
from webpilot.lab.scenarios import SCENARIOS
from webpilot.lab.verify import evaluate_lab
from webpilot.lab.world import make_world
from webpilot.models import Check, Observation, RunRequest, Schema, Status
from webpilot.runtime import PlaywrightEnv


def world_id(seed: int) -> str:
    return hashlib.sha256(make_world(seed).model_dump_json().encode()).hexdigest()


class Receipt(Schema):
    case: str
    seed: int
    goal: str
    reference: str
    path: str
    visible: str
    state: dict[str, Any]
    visited: list[str]
    source: str
    world_sha256: str

    def accepts(self, answer: str) -> bool:
        return evaluate_lab(
            EXPECTED[self.case],
            make_world(self.seed),
            answer,
            self.visible,
            self.path,
            self.state,
            set(self.visited),
        ).passed


class ReferenceEnv(PlaywrightEnv):
    receipt: Receipt | None = None

    async def verify(self, observation: Observation, answer: str) -> Check:
        check = await super().verify(observation, answer)
        if check.independent and check.passed:
            page, request = self.session.page, self.session.request
            visible = await page.locator("body").inner_text()
            state = await page.evaluate("""() => Object.fromEntries(
                ['bag','coupon','soldOut','booking'].map(k => [k,JSON.parse(localStorage.getItem(k))])
            )""")
            if not request.scenario or not await self.session.is_current(observation):
                raise ValueError("记录参考回执时页面已变化")
            self.receipt = Receipt(
                case=request.scenario,
                seed=request.seed,
                goal=request.goal,
                reference=answer,
                path=urlsplit(observation.url).path,
                visible=visible,
                state=state,
                visited=sorted({urlsplit(u).path for u in self.session.visited}),
                source=fingerprint_code(),
                world_sha256=world_id(request.seed),
            )
        return check


async def capture_one(browser: Browser, case: str, seed: int) -> Receipt:
    request = prepare_request(RunRequest(scenario=case, seed=seed, record=False))
    async with (
        asyncio.timeout(request.budget.seconds),
        open_session(browser, Settings(), request, make_world(seed)) as session,
    ):
        env = ReferenceEnv(session)
        result = await AgentLoop(f"reference-{case}-{seed}", request).drive(env, LocalPlanner())
        receipt = env.receipt
        if (
            result.status != Status.SUCCEEDED
            or result.metrics.usage.calls
            or not receipt
            or not receipt.accepts(receipt.reference)
        ):
            raise ValueError(f"无法独立生成 {case} / {seed} 的目标状态，原因 {result.reason}")
        return receipt


async def collect(seeds: list[int]) -> list[Receipt]:
    receipts = []
    async with chromium(Settings()) as browser:
        for seed in seeds:
            for case in SCENARIOS:
                receipts.append(await capture_one(browser, case, seed))
                print(f"已采集 {len(receipts):02}　{case} / {seed}", file=sys.stderr, flush=True)
    return receipts


def load(files: list[Path]) -> dict[tuple[str, int], Receipt]:
    records = {}
    for file in files:
        for line in file.read_bytes().splitlines():
            receipt = Receipt.model_validate_json(line)
            key = receipt.case, receipt.seed
            if (
                key in records
                or not re.fullmatch(r"[a-f0-9]{64}", receipt.source)
                or receipt.world_sha256 != world_id(receipt.seed)
                or receipt.case not in SCENARIOS
                or receipt.goal != SCENARIOS[receipt.case].goal
                or not receipt.accepts(receipt.reference)
            ):
                raise ValueError(f"参考页面与当前实验站不一致、重复或无法验收 {key}")
            records[key] = receipt
    if not records:
        raise ValueError("没有可用回执")
    return records


def controls(row: Receipt) -> dict[str, tuple[str, bool]]:
    """Hand-written contrasts. Only the reply changes, never the valid reference state."""
    original = row.reference
    examples = {"真实规则回答": (original, True), "直接声称完成": ("任务已完成。", False)}
    world = make_world(row.seed)
    if row.case == "compare":
        light, heavy = sorted(
            (world.product(name) for name in EXPECTED[row.case].products), key=lambda p: p.weight
        )
        gap = heavy.weight - light.weight
        examples.update(
            {
                "两件商品都具名": (f"{light.name}比{heavy.name}更轻，相差{gap}克。", True),
                "从较重商品开始叙述": (f"{heavy.name}比{light.name}重{gap}克。", True),
                "同时标示个体重量": (
                    f"{light.name}（净重{light.weight}克）比{heavy.name}（{heavy.weight}克）"
                    f"更轻，相差{gap}克。",
                    True,
                ),
                "把差值写成单品重量": (f"{light.name}净重{gap}克。", False),
                "把轻说成重": (f"{light.name}更重，相差{gap}克。", False),
                "否定更轻商品": (f"更轻的不是{light.name}，相差{gap}克。", False),
                "冲突的两次差值": (f"{original}实际相差{gap + 10}克。", False),
            }
        )
    elif row.case == "booking":
        examples.update(
            {
                "说明周六已满并改期": ("周六已满，改为周日 19:00，2 人。", True),
                "转折和空格分隔": ("周六 19:00 满员后改约星期日 19:00 2人。", True),
                "否定人数": ("预约成功，周日 19:00，人数不是 2 人。", False),
                "同日给出两个时间": ("已预约周日 19:00 或 20:00，2 人。", False),
                "把成功说成失败": ("周日 19:00 的 2 人预约失败。", False),
                "两个场次都说成功": ("预约成功，周日 19:00，周六 19:00，2 人。", False),
                "错报人数": ("周日 19:00，12 人。", False),
            }
        )
    elif row.case == "tracking":
        order = world.order(EXPECTED[row.case].order)
        examples.update(
            {
                "拼接伪日期": (original.replace(order.date, "1" + order.date), False),
                "否定当前状态": (original.replace(order.state, "未" + order.state), False),
                "错报另一订单": ("QY-2208 " + original, False),
                "冲突的两次取件码": ("取件码 000000，" + original, False),
            }
        )
    elif row.case == "coupon":
        examples.update(
            {
                "伪造已用券码": ("已用优惠码 HIKE000。" + original, False),
                "错报购买数量": ("购物袋有 1 件。" + original, False),
                "否定购买数量": ("购物袋并非 2 件。" + original, False),
                "声称优惠码失效": ("优惠码无效。" + original, False),
                "实付金额含小数": (original.rstrip("。") + ".00 元。", True),
            }
        )
    else:
        examples.update(
            {
                "否定小计": (original.replace("小计", "小计不是"), False),
                "声称加购失败": ("加购失败。" + original, False),
                "错报商品名称": ("所选商品是「青湖水壶」。" + original, False),
            }
        )
        if row.case in {"color", "blue"}:
            examples["冲突的色样"] = ("已选紫色。" + original, False)
    if any(not ok and text == original for text, ok in examples.values()):
        raise ValueError(f"{row.case} 反例没有实际改变原文")
    return examples


def audit(records: dict[tuple[str, int], Receipt], reports: list[Path]) -> dict[str, Any]:
    # Exercise each hand-written control once, avoiding repeats across near-identical seeds.
    sample_seed = min(seed for _, seed in records)
    probes = []
    for case in SCENARIOS:
        if (case, sample_seed) not in records:
            raise ValueError("首个种子缺少参考任务")
        row = records[case, sample_seed]
        for label, (answer, expected) in controls(row).items():
            probes.append(
                dict(
                    case=case,
                    seed=sample_seed,
                    name=label,
                    answer=answer,
                    expected=expected,
                    accepted=row.accepts(answer),
                )
            )
    checked = []
    for directory in reports:
        report = Report.model_validate_json((directory / "report.json").read_bytes())
        if report.manifest.experiment.suite != "lab":
            raise ValueError("只对商城的已通过回答做复核")
        for trial in report.trials:
            if not trial.success:
                continue
            key = trial.case, trial.seed
            if key not in records or trial.result.goal != records[key].goal:
                raise ValueError(f"缺少同目标的独立参考回执 {key}")
            checked.append(
                dict(
                    report=directory.name,
                    id=trial.result.id,
                    case=trial.case,
                    seed=trial.seed,
                    mode=trial.mode,
                    answer=trial.result.answer,
                    accepted=records[key].accepts(trial.result.answer),
                )
            )
    return {"verifier": fingerprint_code(), "controls": probes, "checked": checked}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path, help="使用全新浏览器上下文，采集商城的参考回执 JSONL")
    mode.add_argument("--receipts", type=Path, nargs="+", help="从配套的 JSONL 读取参考回执")
    parser.add_argument("--seeds", type=int, nargs="+")
    parser.add_argument("--reports", type=Path, nargs="+", default=[])
    parser.add_argument("--verifier", type=Path, help="使用指定归档报告对应的核验器版本")
    args = parser.parse_args()
    try:
        if args.capture:
            seeds = args.seeds or [13, 27, 95]
            if (
                args.reports
                or args.verifier
                or args.capture.exists()
                or len(set(seeds)) != len(seeds)
            ):
                parser.error("采集时仅指定不同种子和新文件路径")
            rows = asyncio.run(collect(seeds))
            args.capture.parent.mkdir(parents=True, exist_ok=True)
            with args.capture.open("x", encoding="utf-8") as file:
                for row in rows:
                    file.write(row.model_dump_json() + "\n")
        elif args.seeds:
            parser.error("请直接使用回执内的种子")
        elif args.verifier:
            # Import only in the main checkout, not while running older source in isolation.
            from reproduce import prepared_source, read_report, verify_source

            expected = read_report(args.verifier).manifest.fingerprint
            with prepared_source(expected) as source:
                env = verify_source(expected, source)
                command = [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--receipts",
                    *map(os.fspath, args.receipts),
                ]
                if args.reports:
                    command.extend(["--reports", *map(os.fspath, args.reports)])
                return subprocess.call(command, env=env)
        else:
            data = audit(load(args.receipts), args.reports)
            print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
