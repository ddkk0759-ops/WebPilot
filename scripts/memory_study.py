"""Measure fact retention at real decision points by replaying the same DOM history.

This is a text-context diagnostic, not an end-to-end model comparison. A fixed local
planner collects the path once, including optional distractor pages in Chromium.
All alternatives receive identical observations and prior actions, never the query
action, later observations or the evaluator's expected answer.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import re
import statistics
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import context_tokens as tokens
from playwright.async_api import Browser
from reproduce import study_version

from webpilot.agent.context import Turn, make_context
from webpilot.agent.local import LocalPlanner
from webpilot.agent.loop import Events
from webpilot.agent.memory import TraceMemory
from webpilot.browser.session import chromium
from webpilot.config import Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.lab.scenarios import SCENARIOS
from webpilot.models import (
    Action,
    Budget,
    Decision,
    Metrics,
    RunRequest,
    RunResult,
    Schema,
    Status,
    Step,
    Tool,
)
from webpilot.runtime import run

Task = Literal["coupon", "compare"]
CASES: tuple[Task, ...] = ("coupon", "compare")
DETOURS = ("青湖水壶", "流岚旅行包", "晨光露营灯", "高原重装包")
BUDGET = Budget(steps=24, context_chars=6200)
NAMES = {
    "all": "逐页拼接，无总上限",
    "tail": f"逐页拼接，保留末尾 {BUDGET.context_chars:,} 字符",
    "recent": "仅前 5 步的页面与操作，加当前页",
    "no_facts": "有界记忆，去掉事实摘录",
    "actual": "有界记忆，保留事实摘录",
}


class Sample(Schema):
    fingerprint: str
    case: Task
    seed: int
    distractors: bool
    result: RunResult
    steps: list[Step]


class Recorder(Events):
    def __init__(self) -> None:
        self.steps: list[Step] = []

    async def completed(self, step: Step, metrics: Metrics) -> None:
        self.steps.append(step)


class BrowseMore(LocalPlanner):
    """Take a fixed detour after the first lookup, without using its value."""

    def __init__(self) -> None:
        super().__init__()
        self.next_product = 0
        self.returning = False

    async def decide(self, turn: Turn) -> Decision:
        if self.returning:
            self.returning = False
            self.next_product += 1
            return Decision(intent="记忆测试 · 返回列表", action=Action(tool=Tool.BACK))
        if (
            turn.memory.facts
            and self.next_product < len(DETOURS)
            and urlsplit(turn.obs.url).path == "/"
            and not turn.obs.modal
        ):
            label = DETOURS[self.next_product]
            matches = [e for e in turn.obs.elements if e.role == "link" and label in e.name]
            if len(matches) != 1:
                raise ValueError(f"无法唯一定位额外浏览商品 {label}")
            self.returning = True
            return Decision(
                intent="记忆测试 · 打开额外详情",
                action=Action(tool=Tool.CLICK, target=matches[0].id),
            )
        return await super().decide(turn)


async def collect(browser: Browser, case: Task, seed: int, stress: bool) -> Sample:
    req = RunRequest(scenario=case, seed=seed, mode="dom", record=False, budget=BUDGET)
    recorder = Recorder()
    result = await run(
        req,
        settings=Settings(),
        browser=browser,
        planner=BrowseMore() if stress else LocalPlanner(),
        events=recorder,
    )
    return Sample(
        case=case,
        seed=seed,
        distractors=stress,
        result=result,
        steps=recorder.steps,
        fingerprint=fingerprint_code(),
    )


@dataclass(frozen=True)
class Probe:
    sample: Sample
    source: int
    query: int
    fact: str
    contexts: dict[str, str]

    def hit(self, method: str) -> bool:
        return normalize(self.fact) in normalize(self.contexts[method])


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", text)


def locate(sample: Sample) -> tuple[int, int, str]:
    """Take the literal source from visible text, before the first fill or final answer."""
    coupon = sample.case == "coupon"
    needed_tool = Tool.FILL if coupon else Tool.FINISH
    pattern = r"HIKE\d+" if coupon else r"净重\s*\d+\s*克"
    source: tuple[int, str] | None = None
    visits: list[str] = []
    for step in sample.steps:
        obs = step.observation
        page = urlsplit(obs.url).path
        if not step.decision or obs.channels != ["dom"] or not step.outcome.ok:
            raise ValueError("轨迹不是无故障的 DOM 对照")
        if step.decision.intent == "记忆测试 · 返回列表":
            visits.append(obs.title.split(" · ")[0])
        if step.decision.action.tool == needed_tool:
            if not source or source[0] >= step.index:
                raise ValueError("所需事实没有出现在先前页面")
            if normalize(source[1]) in normalize(obs.text + "\n" + sample.result.goal):
                raise ValueError("当前页或目标已给出探针内容，不能测量记忆")
            if visits != (list(DETOURS) if sample.distractors else []):
                raise ValueError(f"额外详情页顺序不一致 {visits}")
            return source[0], step.index, source[1]
        eligible = (
            page == "/guide"
            if coupon
            else (page.startswith("/product/") and "云杉日行包" in obs.title)
        )
        if eligible and not source:
            if not (match := re.search(pattern, obs.text)):
                raise ValueError("来源页缺少可见证据")
            source = step.index, match[0]
    raise ValueError("未到达取用跨页信息的步骤")


def render(goal: str, step: Step, memory: TraceMemory) -> str:
    return make_context(
        goal, step.observation, memory, BUDGET.context_chars, BUDGET.steps + 1 - step.index
    )


def analyze(sample: Sample) -> Probe:
    result, steps = sample.result, sample.steps
    if (
        result.status != Status.SUCCEEDED
        or not result.check
        or not result.check.independent
        or not result.check.passed
        or result.goal != SCENARIOS[sample.case].goal
        or result.metrics.usage.calls
        or [s.index for s in steps] != list(range(1, result.metrics.steps + 1))
    ):
        raise ValueError(f"{sample.case} / {sample.seed} 没有得到完整独立核验轨迹")
    source, query, fact = locate(sample)
    memory = TraceMemory()
    pages: list[str] = []
    for item in steps[:query]:
        # Rebuild from the prefix alone. The current decision and its feedback never enter
        # the contexts under comparison. Check the archived context for every decision.
        actual = render(result.goal, item, memory)
        if (
            not item.context
            or item.context.text != actual
            or item.context_chars != len(actual)
            or item.context.char_limit != BUDGET.context_chars
            or len(actual) > BUDGET.context_chars
        ):
            raise ValueError(f"第 {item.index} 步上下文重算不一致")
        empty = TraceMemory()
        empty.step = item.index - 1
        page_text = render(result.goal, item, empty)
        if item.index == query:
            complete = "\n".join([*pages, page_text])
            memory.facts.clear()
            variants = {
                "all": complete,
                "tail": complete[-BUDGET.context_chars :],
                "recent": "\n".join([*pages[-5:], page_text]),
                "no_facts": render(result.goal, item, memory),
                "actual": actual,
            }
            return Probe(sample, source, query, fact, variants)
        memory.remember(item.observation, item.decision, item.outcome)
        pages.append(page_text + "\n" + memory.recent[-1].line())
    raise ValueError("未找到记忆检查点")


def export_csv(probes: list[Probe], counts: tokens.Counts) -> str:
    data = io.StringIO(newline="")
    out = csv.writer(data, lineterminator="\n")
    out.writerow(
        [
            "case",
            "seed",
            "extra_pages",
            "source_step",
            "query_step",
            "fact",
            "strategy",
            "chars",
            "text_tokens",
            "retained",
        ]
    )
    for p in probes:
        for key, text in p.contexts.items():
            out.writerow(
                [
                    p.sample.case,
                    p.sample.seed,
                    len(DETOURS) if p.sample.distractors else 0,
                    p.source,
                    p.query,
                    normalize(p.fact),
                    key,
                    len(text),
                    counts.get(tokens.digest(text), ""),
                    int(p.hit(key)),
                ]
            )
    return data.getvalue()


def describe(probes: list[Probe], counts: tokens.Counts) -> str:
    seeds = list(dict.fromkeys(p.sample.seed for p in probes))
    expected = [(seed, case, extra) for seed in seeds for case in CASES for extra in (False, True)]
    if (
        not probes
        or [(p.sample.seed, p.sample.case, p.sample.distractors) for p in probes] != expected
        or len({p.sample.fingerprint for p in probes}) != 1
        or not study_version(probes[0].sample.fingerprint)
    ):
        raise ValueError("样本组合不完整、顺序异常或源码版本已变化")
    lines = [
        "# 跨页事实保留测试",
        "",
        "[逐项计数](probes.csv)　·　[浏览器轨迹](traces.jsonl)　·　[实验脚本](../../scripts/memory_study.py)",
        "",
        f"共 {len(probes)} 条独立核验通过的 Chromium 轨迹，种子为 "
        + "、".join(map(str, seeds))
        + "。每个种子分别执行跨页用券、比较背包净重。每项都有正常路径和额外浏览路径。只用 DOM 和本地规则，不调用模型，不计入模型成功率。",
        "",
        "分别在首次填写优惠码前、提交净重比较答案前，检查决策文本中能否找到先前页面上的优惠码或第一件商品的完整净重短语。查找时忽略空白。事实来自可见正文，当前页和目标中均未直接给出。只用当前观察及更早的操作，不包含当步的回答和后续回执。",
        "",
        "逐页拼接使用每个页面的独立结构化文本及当时已发生的动作结果，不重复嵌入更早记忆。每页按常规输入格式构建。末尾截断和近期页面从同一材料截取。有界记忆只包含当前页、计划、最近五步和更早的摘要等，单次上限为 6,200 字符。去掉摘录的对照在生成输入前清空事实队列，相应提示也不再使用这些事实。",
        "",
    ]
    if counts:
        lines.extend(
            [
                "Token 数由配套的 `llama-tokenize` 逐条离线计算，使用 Qwen3-VL-4B-Instruct Q4_K_M 词表。只计算该次决策的页面与记忆文本，不加 BOS、对话模板、工具说明、目标消息、图像或输出。无上限拼接可能超过服务窗口，未实际送入模型。可按[文本摘要](tokens.json)核对分词记录。",
                "",
            ]
        )
    for extra in (False, True):
        rows = [p for p in probes if p.sample.distractors == extra]
        gaps = [p.query - p.source - 1 for p in rows]
        lines.extend(
            [
                "## 额外浏览四个详情页" if extra else "## 常规路径",
                "",
                (
                    "依次打开" + "、".join(DETOURS) + "，每次都返回列表，增加八次操作。"
                    if extra
                    else ""
                )
                + f"来源与使用之间相隔 {min(gaps)} 至 {max(gaps)} 步。",
                "",
                "| 决策输入 | 保留原文 | 平均字符数 | 最长字符数 | 平均文本 Token |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for key, name in NAMES.items():
            lengths = [len(p.contexts[key]) for p in rows]
            measured = [counts[tokens.digest(p.contexts[key])] for p in rows] if counts else []
            mean_tokens = f"{statistics.mean(measured):,.1f}" if measured else "—"
            lines.append(
                f"| {name} | {sum(p.hit(key) for p in rows)}/{len(rows)} | "
                f"{statistics.mean(lengths):,.1f} | {max(lengths):,} | {mean_tokens} |"
            )
        lines.append("")
    lines.extend(
        [
            "## 如何理解结果",
            "",
            "这是同一条轨迹上不同输入构造方式的回放。每个时点只产生一次真实决策，其他方案均离线重算。字符数不等于 Token 数，保留了原文也不意味着模型一定能正确使用。任务共享模板，额外页面固定，不能据此推断长任务成功率。",
            "",
            f"评测核心代码指纹为 `{probes[0].sample.fingerprint}`。运行 `.venv/bin/python scripts/memory_study.py --check reports/memory` 可从原始轨迹重算文本和表格。重新采集可用 `.venv/bin/python scripts/memory_study.py --out reports/my-memory --seeds "
            + " ".join(map(str, seeds))
            + (" --tokenize" if counts else "")
            + "`。",
            "默认校验会重算文本并按其 SHA-256 核对留存的计数。另加 `--tokenize` 会读取本机权重，重新逐条分词。"
            if counts
            else "",
            "",
        ]
    )
    return "\n".join(lines)


def outputs(
    samples: Iterable[Sample], *, tokenize: bool = False, source: Path | None = None
) -> dict[str, str]:
    probes = [analyze(s) for s in samples]
    texts = [text for probe in probes for text in probe.contexts.values()]
    counts: tokens.Counts = {}
    if tokenize:
        counts = tokens.count_texts(texts)
    elif source and (source / "tokens.json").exists():
        counts = tokens.archived(texts, source / "tokens.json")
    files = {"README.md": describe(probes, counts), "probes.csv": export_csv(probes, counts)}
    if counts:
        files["tokens.json"] = tokens.dump(counts)
    return files


async def acquire(seeds: list[int]) -> list[Sample]:
    samples = []
    async with chromium(Settings()) as browser:
        for seed in seeds:
            for case in CASES:
                for stress in (False, True):
                    sample = await collect(browser, case, seed, stress)
                    probe = analyze(sample)
                    samples.append(sample)
                    print(
                        seed,
                        case,
                        "额外浏览" if stress else "常规",
                        f"来源 {probe.source} → 取用 {probe.query}",
                        flush=True,
                    )
    return samples


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="采集真实浏览器轨迹，写入新目录")
    action.add_argument("--check", type=Path, help="只重算已有轨迹和汇总表")
    parser.add_argument("--seeds", nargs="+", type=int)
    parser.add_argument(
        "--tokenize", action="store_true", help="用配套 Qwen3-VL 词表重新测量每段文本的 Token 数"
    )
    args = parser.parse_args()
    try:
        if args.check:
            if args.seeds:
                parser.error("校验时直接使用轨迹中的种子")
            traces = (args.check / "traces.jsonl").read_text(encoding="utf-8").splitlines()
            for name, expected in outputs(
                (Sample.model_validate_json(row) for row in traces),
                tokenize=args.tokenize,
                source=args.check,
            ).items():
                if (args.check / name).read_text(encoding="utf-8") != expected:
                    raise ValueError(f"{name} 与轨迹重算结果不一致")
            print(f"已复核 {len(traces)} 条轨迹及两份汇总文件")
            return 0
        seeds = args.seeds or [13, 27, 95]
        if len(set(seeds)) != len(seeds) or args.out.exists():
            parser.error("请指定不同的随机种子和新目录")
        records = asyncio.run(acquire(seeds))
        files = outputs(records, tokenize=args.tokenize)
        files["traces.jsonl"] = "".join(s.model_dump_json() + "\n" for s in records)
        args.out.mkdir(parents=True)
        for name, data in files.items():
            (args.out / name).write_text(data, encoding="utf-8")
        print("已写入", args.out)
        return 0
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
