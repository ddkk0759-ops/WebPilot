"""Paired same-title lookups on the standalone library. Keep every full replay."""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path

from build_tour import recording
from library_demo import Task, make_request, run
from library_site import BOOKS, BRANCHES, ORIGIN, Library

from webpilot.config import Settings
from webpilot.models import Mode, Status, Tool
from webpilot.storage import Profile


@dataclass(frozen=True)
class Lookup:
    seed: int
    task: Task

    @property
    def filename(self) -> str:
        return f"{self.seed}-{self.task.book.id}-{self.task.branch.id}.html"


def schedule(from_results: bool = False) -> list[Lookup]:
    # A pair uses the same site and branch. Only the requested author changes.
    pair = [book for book in BOOKS if book.title == "潮汐的背面"]
    if len(pair) != 2 or pair[0].author == pair[1].author:
        raise ValueError("需要两位作者的同名书")
    planned = []
    for i, (seed, branch) in enumerate(zip((19, 53, 81), BRANCHES, strict=True)):
        for book in pair if i % 2 == 0 else pair[::-1]:
            planned.append(Lookup(seed, Task(book, branch, from_results)))
    return planned


def review(folder: Path, from_results: bool = False) -> str:
    profiles: list[Profile] = []
    seen: set[str] = set()
    lines = []
    steps = calls = images = tokens = success = first = pairs = 0
    pair_success: list[bool] = []
    initial: dict[int, tuple[str, tuple[str, ...]]] = {}
    direct = 0
    for sample in schedule(from_results):
        book, branch = sample.task.book, sample.task.branch
        target = folder / sample.filename
        view, trace = recording(target, allow_failure=True)
        result = view.result
        if (
            not result
            or view.id in seen
            or not view.profile
            or not view.profile.model
            or view.request != make_request(sample.task, sample.seed, Mode.AUTO)
            or (profiles and view.profile != profiles[0])
        ):
            raise ValueError(f"任务、编号或模型配置与对照不符 {sample.filename}")
        profiles.append(view.profile)
        seen.add(view.id)
        code = Library(sample.seed).codes[book, branch]
        detail = f"{ORIGIN}/books/{book.id}"
        destination = f"{detail}/{branch.id}"
        urls = [s.observation.url for s in trace]
        chosen = next((url for url in urls if url.startswith(f"{ORIGIN}/books/")), "")
        match = chosen == detail
        if from_results:
            if not trace or not trace[0].frame or urls[0] != f"{ORIGIN}/search":
                raise ValueError("对照缺少共同的初始检索结果")
            start = trace[0].observation
            links = [e for e in start.elements if e.name.startswith("查看馆藏")]
            names = tuple(e.name for e in links)
            page = (trace[0].frame, names)
            if (
                len(names) != 2
                or initial.setdefault(sample.seed, page) != page
                or set(names)
                != {f"查看馆藏 《{b.title}》 {b.author} 著" for b in BOOKS if b.title == book.title}
            ):
                raise ValueError("同一对任务的首帧、同名书或候选顺序不符")
            proposal = trace[0].decision
            if (
                proposal
                and proposal.action.tool == Tool.CLICK
                and len(urls) > 1
                and urls[1] == detail
            ):
                direct += 1
        passed = result.status == Status.SUCCEEDED
        if passed and (
            not result.check
            or result.check.evidence != [book.title, book.author, branch.name, code, destination]
            or result.answer != code
            or f"{ORIGIN}/search" not in urls
            or detail not in urls
            or urls[-1] != destination
            or not trace[-1].decision
            or trace[-1].decision.action.tool != Tool.FINISH
            or trace[-1].decision.action.value != code
        ):
            raise ValueError(f"独立核验与归档轨迹不一致 {sample.filename}")
        pair_success.append(passed)
        if len(pair_success) == 2:
            pairs += int(all(pair_success))
            pair_success.clear()
        first += int(match)
        success += int(passed)
        metrics = view.metrics
        steps += metrics.steps
        calls += metrics.usage.calls
        tokens += metrics.usage.tokens
        images += metrics.usage.images
        chosen_label = "正确" if match else "错误" if chosen else "未进入"
        verdict = "通过" if passed else "未通过"
        lines.append(
            f"| {sample.seed} | {branch.name} | {book.author} | `{code}` | {chosen_label} | "
            f"{metrics.steps} | {metrics.replans} | {metrics.usage.tokens:,} | "
            f"[{verdict}]({sample.filename}) |"
        )
    model = profiles[0].model
    count = len(lines)
    key = "library-choice" if from_results else "library"
    option = " --from-results" if from_results else ""
    detail_note = (
        "本组直接从按书名检索的结果页开始。每一对首帧 JPEG 完全相同，候选列表中有两本同名书且顺序相同。"
        f"第一步就点击并进入目标详情页的有 {direct}/{count} 次。生成检索结果的操作由环境完成。"
        if from_results
        else "检索词由模型决定，使用作者作为检索词时，结果页未必同时列出两本同名书。"
    )
    return "\n".join(
        [
            "# 同名书选择对照" if from_results else "# 同名书检索对照",
            "",
            "让同一个智能体在模拟图书馆中查找《潮汐的背面》。两本书书名相同，作者和索书号不同。"
            "每一对使用相同种子与分馆，只改目标作者。每次从新的浏览器上下文开始，轮换作者的执行顺序。"
            "规则策略不参与，没有预设点击路径。点击结果列可离线检查每次的截图、工具调用和最终判定。",
            "",
            f"使用 `{model}` 的自动感知策略，共通过 {success}/{count} 次，"
            f"两位作者均通过的有 {pairs}/{count // 2} 对。首次打开的书目正确 {first}/{count} 次。"
            f"合计 {steps} 步，{calls} 次模型请求，输入 {images} 张图，共 {tokens:,} Token。",
            "",
            "| 种子 | 分馆 | 作者 | 目标索书号 | 首次进入的书目 | 步数 | 重规划 | Token | 结果与回放 |",
            "| ---: | --- | --- | --- | --- | ---: | ---: | ---: | --- |",
            *lines,
            "",
            "索书号只在选定分馆后出现在网页上。成功需要经过检索结果页、访问目标书目的详情页、"
            "停在正确分馆并逐字答对索书号。首次选书按首次观察到的书目详情页判断。" + detail_note,
            "",
            "这是一个新站点上的单一指令模板。书目、分馆和网页均为虚构。"
            "这些运行与两个正式评测集分开统计，不能外推到其他图书馆或开放网站。",
            "",
            "从项目根目录运行以下命令。第一条只复核已保存的回放，第二条会实际请求模型并写入新目录。",
            "",
            "```bash",
            f".venv/bin/python scripts/library_study.py{option} --check reports/{key}",
            f".venv/bin/python scripts/library_study.py{option} --out reports/my-{key}",
            "```",
            "",
        ]
    )


async def collect(folder: Path, from_results: bool) -> None:
    settings = Settings.load()
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
    for sample in schedule(from_results):
        request = make_request(sample.task, sample.seed, Mode.AUTO)
        result = await run(request, sample.task, settings, folder / sample.filename)
        print(
            sample.filename,
            result.status,
            result.metrics.steps,
            result.metrics.usage.tokens,
            flush=True,
        )
    text = await asyncio.to_thread(review, folder, from_results)
    await asyncio.to_thread((folder / "README.md").write_text, text, encoding="utf-8")


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--from-results", action="store_true", help="从相同的同名书结果开始，校验首帧与候选顺序"
    )
    modes = cli.add_mutually_exclusive_group(required=True)
    modes.add_argument("--out", type=Path, help="运行配对检索并保存全部回放，需配置模型")
    modes.add_argument("--check", type=Path, help="仅从已有回放重建并复核汇总")
    args = cli.parse_args()
    try:
        if args.out:
            asyncio.run(collect(args.out, args.from_results))
        else:
            text = review(args.check, args.from_results)
            if text != (args.check / "README.md").read_text(encoding="utf-8"):
                raise ValueError("汇总与实际回放不符")
            print(text.splitlines()[4])
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
