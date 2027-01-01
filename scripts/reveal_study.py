"""Paired synthetic library study. Keep controlled discovery and model decisions separate."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import httpx
from library_site import ORIGIN, Library
from library_variant import SEEDS, VARIANTS, Sample, schedule, shelf_environment
from playwright.async_api import Browser, Page
from pydantic import Field

from webpilot.agent.context import Turn
from webpilot.agent.loop import AgentLoop
from webpilot.agent.model import ModelPlanner
from webpilot.agent.planner import Planner
from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Action, Box, Decision, Observation, Schema, Status, Tool, Usage
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import export
from webpilot.web.trace import read_trace

Strategy = Literal["probe", "model"]
SEARCH = ORIGIN + "/search"
SHELF = ORIGIN + "/books/"


def harness() -> str:
    root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for name in (
        "reveal_study.py",
        "library_site.py",
        "library_demo.py",
        "library_variant.py",
        "library/site.css",
        "library/reveal.css",
        "library/reveal.js",
    ):
        digest.update(name.encode())
        digest.update((root / name).read_bytes())
    return digest.hexdigest()


def control(context: str, number: int) -> str:
    tail = context.rpartition("控件编号\n")[2]
    return next((line for line in tail.splitlines() if line.startswith(f"[{number}] ")), "")


class Probe:
    """A scripted user with the requested author and branch, never the expected code."""

    def __init__(self, author: str, branch: str):
        self.usage = Usage()
        self.author = author
        self.branch = branch

    async def decide(self, turn: Turn) -> Decision:
        def move(tool: str, target: int | None = None, value: str = "") -> Decision:
            return Decision(
                action=Action(tool=Tool(tool), target=target, value=value),
                intent="受控检查 · " + tool,
            )

        if re.search(r"未收录 · 仅有书目资料\s+" + re.escape(self.author) + r"\s+著", turn.context):
            return move("finish", value="未收录")
        if match := re.search(r"索书号\s*(I\d{3}-\d{3})", turn.context):
            return move("finish", value=match[1])
        for e in turn.obs.elements:
            line = control(turn.context, e.id)
            if not line or e.disabled or not e.visible:
                continue
            if e.name == "查看馆藏" and self.author in line:
                return move("click", e.id)
            if self.branch in e.name and e.role == "link":
                return move("click", e.id)
        for e in turn.obs.elements:
            line = control(turn.context, e.id)
            if not line or e.disabled or not e.visible:
                continue
            if e.role == "scrollarea":
                return move("scroll", e.id, "down")
            if e.role == "hover" and self.author in line:
                return move("hover", e.id)
        return move("stop", value="当前输入中没有可唯一确认的下一项")


class Witness(Recorder):
    """Measure the centre hit and bounding box outside the prompt, before each decision."""

    def __init__(self, journal: Journal, uid: str, page: Page, book_id: str):
        super().__init__(journal, uid)
        self.page = page
        self.book_id = book_id
        self.boxes: list[Box | None] = []

    async def observed(self, index: int, observation: Observation) -> str | None:
        box = None
        if observation.url == SEARCH:
            raw = await self.page.evaluate(
                """id => {
                  const n = document.querySelector('[data-book="' + id + '"]');
                  if (!n || !n.getClientRects().length) return null;
                  const {x,y,width,height} = n.getBoundingClientRect();
                  if (!n.contains(document.elementFromPoint(x+width/2,y+height/2))) return null;
                  return {x,y,width,height};
                }""",
                self.book_id,
            )
            if raw:
                box = Box.model_validate(raw)
        self.boxes.append(box)
        return await super().observed(index, observation)


class Protocol(Schema):
    policy: Strategy
    seeds: tuple[int, ...]
    model: str
    browser: str
    code: str
    harness: str


class SampleData(Schema):
    key: str
    run_id: str
    sha256: str
    boxes: list[Box | None] = Field(max_length=9)


class Score(Schema):
    key: str
    variant: str
    visible: bool
    numbered: bool
    in_context: bool
    first_correct: bool
    wrong_detail: bool
    passed: bool
    calls: int
    tokens: int
    steps: int
    error: str


def same_box(a: Box, b: Box) -> bool:
    return all(abs(getattr(a, key) - getattr(b, key)) <= 2 for key in Box.model_fields)


def assess(folder: Path, plan: Protocol, case: Sample, data: SampleData) -> Score:
    path = folder / (case.key + ".zip")
    if case.key != data.key or hashlib.sha256(path.read_bytes()).hexdigest() != data.sha256:
        raise ValueError("对照顺序或轨迹摘要不符")
    view, steps = read_trace(path)
    result = view.result
    if (
        not result
        or data.run_id != view.id
        or view.request != case.request(record=plan.policy == "model")
        or not view.profile
        or view.profile.model != plan.model
        or len(data.boxes) != len(steps)
        or (plan.policy == "probe" and view.metrics.usage.calls)
        or (plan.policy == "model" and not view.metrics.usage.calls)
    ):
        raise ValueError("配置、观察数量或用量不符")
    urls = [s.observation.url for s in steps]
    if not urls or urls[0] != SEARCH:
        raise ValueError("缺少检索结果初态")
    numbered = prompted = False
    for step, box in zip(steps, data.boxes, strict=True):
        if not box:
            continue
        if step.observation.url != SEARCH:
            raise ValueError("目标位置不属于检索页面")
        matches = [
            e
            for e in step.observation.elements
            if e.visible
            and not e.disabled
            and e.box
            and same_box(e.box, box)
            and e.name == "查看馆藏"
        ]
        if len(matches) == 1 and step.context:
            numbered = True
            line = control(step.context.text, matches[0].id)
            prompted |= "查看馆藏" in line and case.task.book.author in line
    opened = [url for url in urls if url.startswith(SHELF)]
    passed = result.status == Status.SUCCEEDED
    book, branch = case.task.book, case.task.branch
    if passed:
        if case.variant == "absent":
            answer = "未收录"
            evidence = [book.title, book.author, answer]
            final = SEARCH
        else:
            answer = Library(case.seed).codes[book, branch]
            final = f"{case.detail}/{branch.id}"
            evidence = [book.title, book.author, branch.name, answer, final]
            if case.detail not in urls:
                raise ValueError("没有经过书目详情页")
        last = steps[-1]
        if (
            not result.check
            or result.check.evidence != evidence
            or result.answer.strip() != answer
            or urls[-1] != final
            or not last.decision
            or last.decision.action.tool != Tool.FINISH
            or last.decision.action.value.strip() != answer
            or any(text not in last.observation.text for text in evidence[:3])
            or answer not in last.observation.text
        ):
            raise ValueError("终态、页面证据或回答不符")
    return Score(
        key=case.key,
        variant=case.variant,
        passed=passed,
        visible=any(data.boxes),
        numbered=numbered,
        in_context=prompted,
        first_correct=bool(opened and opened[0] == case.detail),
        wrong_detail=any(url.split("/")[4] != book.id for url in opened),
        calls=view.metrics.usage.calls,
        tokens=view.metrics.usage.tokens,
        steps=view.metrics.steps,
        error=result.error_code or "",
    )


async def collect(
    folder: Path,
    plan: Protocol,
    case: Sample,
    browser: Browser,
    settings: Settings,
    client: httpx.AsyncClient,
) -> SampleData:
    model = plan.policy == "model"
    request = case.request(record=model)
    with TemporaryDirectory() as directory:
        journal = Journal(Path(directory))
        view = journal.create(
            request, model=settings.model.model_copy(update={"model": plan.model})
        )
        journal.transition(view.id, Status.RUNNING)
        async with shelf_environment(browser, case, request) as env:
            witness = Witness(journal, view.id, env.session.page, case.task.book.id)
            loop = AgentLoop(view.id, request, witness)
            planner: Planner = (
                ModelPlanner(settings.model, client)
                if model
                else Probe(case.task.book.author, case.task.branch.name)
            )
            try:
                async with asyncio.timeout(request.budget.seconds):
                    result = await loop.drive(env, planner)
            except TimeoutError:
                result = loop.result(Status.TIMEOUT, "任务超时", "timeout")
            if result.error_code in {"model_unavailable", "model_http", "browser_missing"}:
                raise RuntimeError(result.reason)
        journal.finish(result)
        body = export(journal, view.id, "zip")
        path = folder / (case.key + ".zip")
        with path.open("xb") as handle:
            handle.write(body)
        return SampleData(
            key=case.key,
            run_id=view.id,
            sha256=hashlib.sha256(body).hexdigest(),
            boxes=witness.boxes[: result.metrics.steps],
        )


def load(folder: Path, *, partial: bool = False) -> tuple[Protocol, list[Score]]:
    plan = Protocol.model_validate_json((folder / "protocol.json").read_bytes())
    if plan.harness != harness():
        raise ValueError("请使用与采集时相同的图书馆夹具与检查程序")
    cases = schedule(plan.seeds)
    samples = [
        SampleData.model_validate_json(s)
        for s in (folder / "samples.jsonl").read_bytes().splitlines()
    ]
    if len(samples) > len(cases) or (not partial and len(samples) != len(cases)):
        raise ValueError("样本数量与计划不符")
    if len({d.run_id for d in samples}) != len(samples):
        raise ValueError("运行编号重复")
    scores = []
    initial: dict[tuple[str, int], tuple[str, bytes | None]] = {}
    for case, data in zip(cases[: len(samples)], samples, strict=True):
        scores.append(assess(folder, plan, case, data))
        if case.variant != "absent":
            _, steps = read_trace(folder / (case.key + ".zip"))
            obs = steps[0].observation
            start = (obs.text, obs.preview)
            if initial.setdefault((case.variant, case.seed), start) != start:
                raise ValueError("仅改变作者时同种子检索初态不一致")
    return plan, scores


def report(plan: Protocol, scores: list[Score]) -> str:
    present = [s for s in scores if s.variant != "absent"]
    missing = [s for s in scores if s.variant == "absent"]
    is_model = plan.policy == "model"
    label = "模型决策" if is_model else "固定操作检查"
    about = (
        f"由 {plan.model} 独立决策。每条压缩包保留决策上下文、截图、动作和核验结果。"
        if is_model
        else "按输入里的编号、书目作者和分馆名执行固定逻辑，读到索书号再作答。未调用模型，不代表智能体自主成功率。"
    )
    lines = [
        f"# 图书馆控件迁移 · {label}",
        "",
        about + f"自动感知，执行代码 {plan.code[:12]}，Chromium {plan.browser}。",
        "",
        f"有馆藏时通过 {sum(s.passed for s in present)}/{len(present)}。"
        f"未收录时答对 {sum(s.passed for s in missing)}/{len(missing)}，"
        f"其中 {sum(s.wrong_detail for s in missing)} 次任务误入其他书目。"
        f"全组 {sum(s.calls for s in scores)} 次模型请求，{sum(s.tokens for s in scores):,} Token。",
        "",
        "| 页面 | 任务数 | 入口可见 | 有可操作编号 | 上下文包含编号和作者 | 首次选对 | 曾进入错误书目 | 通过 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, title in VARIANTS.items():
        group = [s for s in scores if s.variant == key]
        first = "—" if key == "absent" else str(sum(s.first_correct for s in group))
        lines.append(
            f"| {title} | {len(group)} | {sum(s.visible for s in group)} | {sum(s.numbered for s in group)} | "
            f"{sum(s.in_context for s in group)} | {first} | {sum(s.wrong_detail for s in group)} | {sum(s.passed for s in group)} |"
        )
    lines.extend(
        [
            "",
            "每列按任务计。可见由独立观察器检查指定入口中心是否落在自身或其子元素上。"
            "编号要求控件与入口边框相符。上下文只计文本控件表中同一行同时写明编号、入口和目标作者的任务。"
            "首次选对按首次观察到的详情页判断，随后纠错仍可通过。未收录行展示不可点击的同名字样，此行出现编号代表误识别。",
            "",
            "除未收录组外，同页成对更换目标作者，核对首屏正文一致，录屏时还要求首帧一致。"
            "未收录组按目标作者设置不同的缺书行。按网页提示答「未收录」才能通过。"
            "检索结果与局部加载均由隔离页面提供，不访问真实图书馆。单一模板和有限书目只能用于功能对照。",
            "",
            "## 全部运行",
            "",
            "| 种子 | 页面 | 目标 | 结果 | 步数 | Token | 轨迹 |",
            "|---|---|---|---|---:|---:|---|",
        ]
    )
    for case, score in zip(schedule(plan.seeds), scores, strict=True):
        status = "通过" if score.passed else score.error or "未通过"
        lines.append(
            f"| {case.seed} | {VARIANTS[case.variant]} | {case.task.book.author} · {case.task.branch.name} | "
            f"{status} | {score.steps} | {score.tokens} | [{case.key}]({case.key}.zip) |"
        )
    return "\n".join(
        [
            *lines,
            "",
            "用项目根目录下的命令复核，最后一个参数填此报告所在目录。",
            "",
            "~~~bash",
            ".venv/bin/python scripts/reveal_study.py --check <报告目录>",
            "~~~",
            "",
        ]
    )


def summarize(folder: Path, *, check: bool) -> None:
    plan, scores = load(folder)
    outputs = {
        "README.md": report(plan, scores),
        "scores.json": json.dumps([s.model_dump() for s in scores], ensure_ascii=False, indent=2)
        + "\n",
    }
    for name, value in outputs.items():
        path = folder / name
        if check:
            if path.read_bytes() != value.encode():
                raise ValueError("复核结果不一致 " + name)
        else:
            path.write_bytes(value.encode())
    print(f"{plan.policy} 复核通过 {len(scores)} 条，任务成功 {sum(s.passed for s in scores)} 条")


async def run(
    folder: Path, policy: Strategy, seeds: tuple[int, ...], port: int, resume: bool
) -> None:
    cases = schedule(seeds)
    if not 1 <= port <= 65535:
        raise ValueError("本机端口号无效")
    settings = Settings(model=ModelConfig(base_url=f"http://127.0.0.1:{port}/v1"))
    async with chromium(settings) as browser, httpx.AsyncClient(trust_env=False) as client:
        plan = Protocol(
            policy=policy,
            seeds=seeds,
            browser=browser.version,
            code=fingerprint_code(),
            harness=harness(),
            model=settings.model.model if policy == "model" else "受控检查（未调用模型）",
        )
        path = folder / "samples.jsonl"
        if resume:
            saved, scores = load(folder, partial=True)
            if saved != plan:
                raise ValueError("版本、浏览器、策略或种子不同，不能续跑")
            offset = len(scores)
        else:
            await asyncio.to_thread(folder.mkdir, exist_ok=False, parents=True)
            (folder / "protocol.json").write_text(
                plan.model_dump_json(indent=2) + "\n", encoding="utf-8"
            )
            path.touch(exist_ok=False)
            offset = 0
        for i, case in enumerate(cases[offset:], offset + 1):
            data = await collect(folder, plan, case, browser, settings, client)
            score = assess(folder, plan, case, data)
            with path.open("ab") as stream:
                stream.write(data.model_dump_json().encode() + b"\n")
            print(
                f"{i}/{len(cases)} {case.key} {score.error or 'ok'} {score.steps} steps {score.tokens} tokens",
                flush=True,
            )
    summarize(folder, check=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", type=Path, help="复核采集目录，不启动浏览器或调用模型")
    group.add_argument("--out", type=Path)
    parser.add_argument("--policy", choices=("probe", "model"), default="probe")
    parser.add_argument("--seeds", type=int, nargs="+", default=SEEDS)
    parser.add_argument("--port", type=int, default=8181)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    try:
        if args.check:
            summarize(args.check, check=True)
        else:
            asyncio.run(run(args.out, args.policy, tuple(args.seeds), args.port, args.resume))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
