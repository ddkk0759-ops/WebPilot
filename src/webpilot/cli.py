"""Command-line interface. Settings, browser scope and credentials stay server-side."""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from playwright.async_api import Error
from pydantic import ValidationError

from webpilot.agent.loop import Events
from webpilot.browser.session import chromium
from webpilot.config import Settings
from webpilot.eval.benchmark import benchmark
from webpilot.eval.gym import check_gym, run_gym
from webpilot.eval.miniwob import BENCH_TASKS, PANEL_TASKS, TASKS
from webpilot.eval.report import Experiment, Trial
from webpilot.lab.intent import prepare_request
from webpilot.lab.scenarios import SCENARIOS
from webpilot.models import (
    Budget,
    FieldQuery,
    Metrics,
    Mode,
    Observation,
    Policy,
    RowCondition,
    RunRequest,
    RunResult,
    Status,
    Step,
    WriteOperation,
)
from webpilot.runtime import run
from webpilot.storage import Journal, MissingRun, Profile, Recorder, RunView


def policy_flags(cmd: argparse.ArgumentParser) -> None:
    cmd.add_argument("--policy", choices=list(Policy), default=Policy.LOCAL)
    cmd.add_argument("--max-steps", type=int, default=16)
    cmd.add_argument("--timeout", type=float, default=180, help="单任务最长秒数")
    cmd.add_argument(
        "--action-timeout-ms",
        type=int,
        default=2500,
        help="Playwright 单个动作限时（毫秒）。BrowserGym 内部动作由环境管理",
    )
    cmd.add_argument("--token-budget", type=int, default=80000)
    cmd.add_argument("--replans", type=int, default=4)
    cmd.add_argument("--context-chars", type=int, default=6200)


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="webpilot", description="多模态浏览器智能体与实验工作台")
    sub = cli.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="列出内置任务")
    preview = sub.add_parser("preview", help="核对实验商城的指令和操作范围，不执行任务")
    source = preview.add_mutually_exclusive_group(required=True)
    source.add_argument("--case", choices=list(SCENARIOS))
    source.add_argument("--goal")
    preview.add_argument("--json", action="store_true")
    table = sub.add_parser("table", help="只读查表，按列名与行条件提取一个原值，不调用模型")
    source = table.add_mutually_exclusive_group(required=True)
    source.add_argument("--sample", action="store_true", help="使用内置的接驳班车示例")
    source.add_argument("--csv", type=Path, help="本地 UTF-8 CSV 或 TSV 小表")
    source.add_argument("--url", help="白名单内的静态 HTTPS 页面，禁用页面脚本")
    table.add_argument("--field", action="append", required=True, help="要返回的一列")
    table.add_argument(
        "--where",
        action="append",
        required=True,
        metavar="列名=值",
        help="重复指定 1 到 4 个条件，须同时匹配同一行",
    )
    output = table.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="输出结果和行列凭据")
    output.add_argument(
        "--ask", action="store_true", help="可消除歧义时在终端补充一个条件后重新查询"
    )
    sub.add_parser("doctor", help="检测浏览器、模型与评测环境")
    archive = sub.add_parser("export", help="将已完成的本机任务导出为离线网页或 ZIP")
    archive.add_argument("run_id", help="32 位完整任务编号")
    archive.add_argument(
        "--format",
        choices=["html", "zip", "summary"],
        default="html",
        help="html 完整回放，zip 结构化轨迹，summary 仅操作与用量统计",
    )
    archive.add_argument("--out", type=Path, help="目标文件，默认写入当前目录")
    replay = sub.add_parser("replay", help="离线检查已导出的 ZIP 轨迹，可另存为交互网页")
    replay.add_argument("source", type=Path, help="webpilot export --format zip 生成的文件")
    projection = replay.add_mutually_exclusive_group()
    projection.add_argument("--out", type=Path, help="新建完整 HTML 回放，省略时只核对记录")
    projection.add_argument("--summary", type=Path, help="新建只含操作类型、结果和用量的统计摘要")
    report = sub.add_parser("report", help="合并一份或多份实验记录为离线交互报告")
    report.add_argument("directories", type=Path, nargs="+", help="内有 report.json 的报告目录")
    report.add_argument("--out", required=True, type=Path, help="写入新的 HTML 文件")
    web = sub.add_parser("serve", help="启动本机控制台")
    web.add_argument("--port", type=int, default=8765)
    web.add_argument("--open", action="store_true", help="服务就绪后打开浏览器")
    web.add_argument(
        "--local-model",
        choices=["off", "auto", "require"],
        default="off",
        help="是否托管本地 llama.cpp 进程。默认只连接已启动的端点",
    )
    cmd = sub.add_parser("run", help="执行一个任务")
    target = cmd.add_mutually_exclusive_group(required=True)
    target.add_argument("--case", choices=list(SCENARIOS), help="内置任务编号")
    target.add_argument("--goal", help="自然语言目标")
    cmd.add_argument("--seed", type=int, default=42)
    cmd.add_argument("--mode", choices=list(Mode), default=Mode.AUTO)
    cmd.add_argument("--start-url", help="显式允许的 HTTPS 站点，需搭配 --goal 和 --policy model")
    cmd.add_argument(
        "--trust-fake-ip",
        action="store_true",
        help="信任本机代理的 198.18.0.0/16 合成 DNS，仅适用于已允许的 HTTPS 域名",
    )
    cmd.add_argument("--expect-text", help="目标页需要包含的可见文字")
    cmd.add_argument("--expect-answer", help="最终答案需与该文本一致，忽略多余空白")
    cmd.add_argument("--expect-title", help="目标页的完整标签页标题")
    cmd.add_argument("--expect-url", help="目标页的完整网址")
    cmd.add_argument(
        "--verify-field",
        action="append",
        metavar="字段名",
        help="从当前页的定义或表格独立核验一个答案原文",
    )
    cmd.add_argument(
        "--where",
        action="append",
        metavar="列名=值",
        help="配合 --verify-field 定位唯一一行，可指定 1 到 4 个不同列，须同时满足",
    )
    cmd.add_argument("--headed", action="store_true", help="在有界面的 Chromium 中执行")
    cmd.add_argument("--pace", type=int, default=0, help="相邻步骤间隔，单位为毫秒")
    cmd.add_argument("--json", action="store_true", help="只打印结构化最终结果")
    cmd.add_argument("--no-record", action="store_true", help="不记录回放截图")
    cmd.add_argument("--no-history", action="store_true", help="不写入本机历史")
    cmd.add_argument("--replay", type=Path, help="同时将本次内置任务导出到新的离线 HTML 文件")
    policy_flags(cmd)
    cmd.add_argument(
        "--reuse-navigation",
        action="store_true",
        help="在明确加购回执后，复用一次打开购物袋的只读导航",
    )
    cmd.add_argument(
        "--stop-on-evidence",
        action="store_true",
        help="在内置商城模型自动模式中，用两次公开页面读取复核不可行条件，提前停止",
    )
    gym = sub.add_parser("gym", help="运行单个 BrowserGym / MiniWoB++ 任务并查看环境奖励")
    gym.add_argument("--case", required=True, choices=BENCH_TASKS, help="MiniWoB++ 任务编号")
    gym.add_argument("--seed", type=int, default=42)
    gym.add_argument("--mode", choices=list(Mode), default=Mode.AUTO)
    gym.add_argument("--json", action="store_true", help="只打印结构化最终结果")
    gym.add_argument("--replay", type=Path, help="同时导出本次任务的离线 HTML 回放")
    policy_flags(gym)
    bench = sub.add_parser("bench", help="运行同任务、同种子的对照评测")
    bench.add_argument("--suite", choices=["lab", "miniwob"], default="lab")
    bench.add_argument("--cases", nargs="+", help="默认运行商城全部任务或 MiniWoB++ 常规十项")
    bench.add_argument(
        "--modes", choices=list(Mode), nargs="+", default=["auto", "dom", "ax", "fusion"]
    )
    bench.add_argument("--seeds", type=int, nargs="+", default=[42])
    bench.add_argument("--out", type=Path, help="空输出目录，默认在 reports 下生成")
    bench.add_argument("--resume", action="store_true", help="从相同代码和参数的 --out 目录继续")
    policy_flags(bench)
    bench.add_argument(
        "--reuse-navigation", action="store_true", help="启用商城自动模式的只读导航复用"
    )
    for command in (cmd, bench):
        command.add_argument(
            "--finish-from-receipt",
            action="store_true",
            help="商城模型自动模式下，重读并核对回执后尝试在本机整理答案",
        )
    return cli


def budget(args: argparse.Namespace) -> Budget:
    return Budget(
        steps=args.max_steps,
        seconds=args.timeout,
        action_ms=args.action_timeout_ms,
        tokens=args.token_budget,
        replans=args.replans,
        context_chars=args.context_chars,
    )


class Console(Events):
    def __init__(self, recorder: Recorder | None, quiet: bool) -> None:
        self.recorder = recorder
        self.quiet = quiet

    def before_write(self, operation: WriteOperation) -> None:
        if self.recorder:
            self.recorder.before_write(operation)

    async def completed(self, step: Step, metrics: Metrics) -> None:
        if self.recorder:
            await self.recorder.completed(step, metrics)
        if not self.quiet:
            title = step.decision.intent if step.decision else "请求重新决策"
            icon = "✓" if step.outcome.ok else "↻" if step.replan else "×"
            print(
                f"{step.index:02d} {icon} {title} · {step.outcome.detail} · {step.elapsed_ms} ms",
                flush=True,
            )

    async def observed(self, index: int, observation: Observation) -> str | None:
        return await self.recorder.observed(index, observation) if self.recorder else None


class GymConsole(Console):
    """Gym owns the episode. Only collect frames in memory for requested exports."""

    def __init__(self, *, quiet: bool, record: bool) -> None:
        super().__init__(None, quiet)
        self.record = record
        self.steps: list[Step] = []

    async def completed(self, step: Step, metrics: Metrics) -> None:
        if self.record:
            self.steps.append(step)
        await super().completed(step, metrics)


def save_recording(target: Path, data: bytes, quiet: bool) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as output:
        output.write(data)
    if not quiet:
        print("离线回放", target.resolve())


async def gym_one(args: argparse.Namespace, settings: Settings) -> int:
    if args.replay and args.replay.exists():
        raise ValueError("回放输出文件已存在，请换用新路径")
    request = RunRequest(
        goal="miniwob." + args.case,
        mode=args.mode,
        policy=args.policy,
        seed=args.seed,
        record=bool(args.replay),
        budget=budget(args),
    )
    if request.policy == Policy.LOCAL and request.mode == Mode.VISION:
        raise ValueError("纯视觉模式需要模型策略")
    check_gym((args.case,))
    if not args.json:
        print(
            f"BrowserGym · {request.goal} · {request.policy} / {request.mode} · seed {request.seed}",
            flush=True,
        )
    events = GymConsole(quiet=args.json, record=request.record)
    started = datetime.now(UTC)
    result = await run_gym(
        args.case,
        seed=request.seed,
        mode=request.mode,
        policy=request.policy,
        budget=request.budget,
        settings=settings,
        events=events,
        record=request.record,
    )
    if not args.json:
        print("环境目标", result.goal)
    if args.replay:
        from webpilot.web.replay import offline_html

        request.goal = result.goal
        view = RunView(
            id=result.id,
            created_at=started,
            updated_at=datetime.now(UTC),
            status=result.status,
            request=request,
            metrics=result.metrics,
            result=result,
            revision=len(events.steps) + 1,
            profile=Profile.from_request(request, settings.model),
        )
        save_recording(args.replay, offline_html(view, events.steps), args.json)
    return print_result(result, args.json)


def field_query(name: str | list[str] | None, where: str | list[str] | None) -> FieldQuery | None:
    if name is None:
        if where is not None:
            raise ValueError("--where 需要搭配 --verify-field")
        return None
    if isinstance(name, list):
        if len(name) != 1:
            raise ValueError("--verify-field 每次只允许指定一个字段")
        name = name[0]
    if where is None:
        return FieldQuery(name=name)
    terms = [where] if isinstance(where, str) else where
    if not 1 <= len(terms) <= 4:
        raise ValueError("--where 请指定 1 到 4 个不同列")
    conditions = []
    for term in terms:
        parts = re.split("[=＝]", term, maxsplit=1)
        if len(parts) != 2 or not all(value.strip() for value in parts):
            raise ValueError("--where 需要填写列名和值，例如 --where '站点=西门'")
        conditions.append(RowCondition(column=parts[0], value=parts[1]))
    return FieldQuery(name=name, where=conditions[0] if len(terms) == 1 else tuple(conditions))


def add_condition(query: FieldQuery, label: str | None, value: str) -> FieldQuery:
    if label:
        extra = RowCondition(column=label, value=value)
    else:
        entry = field_query(query.name, value)
        if not entry or not entry.conditions:
            raise ValueError("请补充列名和值")
        extra = entry.conditions[0]
    return FieldQuery(name=query.name, where=(*query.conditions, extra))


def table_command(args: argparse.Namespace) -> int:
    from webpilot.browser.lookup import (
        SAMPLE,
        TableResult,
        lookup_local,
        lookup_url,
        read_csv,
        render_table,
    )

    if len(args.field) != 1:
        raise ValueError("--field 每次只能查一个字段")
    query = field_query(args.field, args.where)
    if not query or not query.conditions:
        raise ValueError("请指定 --field 和 --where")
    if args.url is not None:
        settings = Settings.load()
        html = ""
    else:
        settings = Settings()
        html = read_csv(args.csv) if args.csv else render_table(SAMPLE)

    async def execute(request: FieldQuery) -> TableResult:
        try:
            async with asyncio.timeout(25), chromium(settings) as browser:
                if args.url is not None:
                    return await lookup_url(browser, request, args.url, settings.allowed_origins)
                return await lookup_local(browser, request, html)
        except TimeoutError as exc:
            raise ValueError("本次查表超时，没有返回结果") from exc

    # Let the browser close before waiting for a person. Each additional
    # condition gets two fresh readings. Never infer a choice from silence.
    while True:
        result = asyncio.run(execute(query))
        if args.json:
            print(result.model_dump_json(indent=2))
            break
        if result.answer:
            print(result.answer)
        print(result.check.detail)
        hint = result.check.field_clarification
        if not result.ambiguous_rows or len(query.conditions) >= 4:
            break
        if not args.ask:
            field = hint.name if hint else "另一列名"
            print(
                f"共有 {result.ambiguous_rows} 行。可补充 --where '{field}=所需的值' 或使用 --ask。"
            )
            break
        prompt = f"「{hint.name}」的原文" if hint else "另一个条件，格式为 列名=值"
        try:
            value = input(
                f"共有 {result.ambiguous_rows} 行。请输入{prompt}。直接回车结束查询。\n> "
            ).strip()
        except EOFError:
            break
        if not value:
            break
        query = add_condition(query, hint.name if hint else None, value)
    return 0 if result.check.passed else 2


async def run_one(args: argparse.Namespace, settings: Settings) -> int:
    if args.replay:
        if args.start_url or args.no_history or args.no_record:
            raise ValueError("--replay 仅用于开启本地历史和截图的实验站任务")
        if args.replay.exists():
            raise ValueError("回放输出文件已存在，请换用新路径")
    request = prepare_request(
        RunRequest(
            scenario=args.case,
            reuse_navigation=args.reuse_navigation,
            stop_on_evidence=args.stop_on_evidence,
            finish_from_receipt=args.finish_from_receipt,
            goal=args.goal or "",
            mode=args.mode,
            policy=args.policy,
            seed=args.seed,
            start_url=args.start_url,
            expect_text=args.expect_text,
            expect_url=args.expect_url,
            expect_title=args.expect_title,
            expect_answer=args.expect_answer,
            verify_field=field_query(args.verify_field, args.where),
            record=not (args.no_record or args.no_history or args.start_url),
            budget=budget(args),
            pace_ms=args.pace,
        )
    )
    settings.headless = not args.headed
    settings.trust_fake_ip = args.trust_fake_ip
    recorder = None
    # External site histories are deliberately ephemeral, including their query strings.
    if not (args.no_history or args.start_url):
        journal = Journal(settings.data_dir)
        view = journal.create(request, model=settings.model)
        journal.transition(view.id, Status.RUNNING)
        recorder = Recorder(journal, view.id)
    if not args.json:
        print(f"WebPilot · {request.policy} / {request.mode} · seed {request.seed}")
        print(request.goal, flush=True)
    try:
        result = await run(
            request,
            settings=settings,
            events=Console(recorder, args.json),
            run_id=recorder.uid if recorder else None,
        )
    except asyncio.CancelledError:
        if recorder:
            recorder.journal.abort(recorder.uid)
        raise
    except Exception:
        if recorder:
            recorder.journal.abort(recorder.uid, "internal", "命令行任务异常终止")
        raise
    if recorder:
        saved = recorder.journal.finish(result)
        if saved.result:
            result = saved.result
        if args.replay:
            from webpilot.web.replay import export

            data = export(recorder.journal, result.id, "html")
            save_recording(args.replay, data, args.json)
    return print_result(result, args.json, recorded=bool(recorder))


def print_result(result: RunResult, as_json: bool, *, recorded: bool = False) -> int:
    if as_json:
        print(result.model_dump_json(indent=2))
    else:
        stats = result.metrics
        print(
            f"\n{result.status} · {stats.steps} 步 · {stats.elapsed_ms / 1000:.2f} s · "
            f"{stats.usage.calls} 次模型调用 · {stats.usage.tokens} Token"
        )
        print(result.answer or result.reason)
        if stats.receipt_answers:
            print(f"本机按回执整理答案 {stats.receipt_answers} 次，整理步骤未调用模型")
        if result.answer and result.status == Status.UNVERIFIED:
            print(result.reason)
        if result.check and result.check.field_evidence:
            print(result.check.detail)
        if result.check and (hint := result.check.field_clarification):
            print(
                f"找到 {hint.matches} 行。请核对第 {hint.column} 列「{hint.name}」，"
                f"在指令中补充条件，并加上 --where '{hint.name}=所需的值'。"
            )
        if result.check and (audit := result.check.assessment):
            if audit.stop_reason:
                print("实验站复核 · " + audit.stop_reason + "，未发生业务写入")
            elif audit.effects is None:
                print("实验站复核 · 写入记录不完整")
            elif audit.commits or audit.violations:
                print(f"实验站复核 · {audit.commits} 次业务写入，重复 {audit.repeated} 次")
                if audit.violations:
                    print("、".join(audit.violations))
        if recorded:
            print("本地轨迹", result.id)
    return (
        0 if result.status == Status.SUCCEEDED else 2 if result.status == Status.UNVERIFIED else 1
    )


def progress(index: int, total: int, trial: Trial) -> None:
    print(
        f"[{index:>3}/{total}] seed={trial.seed} {trial.case:<22} {trial.mode:<7} "
        f"{trial.result.status:<12} {trial.result.metrics.steps:>2} 步 "
        f"{trial.result.metrics.elapsed_ms:>6} ms",
        flush=True,
    )


async def run_bench(args: argparse.Namespace, settings: Settings) -> int:
    experiment = Experiment(
        suite=args.suite,
        reuse_navigation=args.reuse_navigation,
        finish_from_receipt=args.finish_from_receipt,
        modes=tuple(args.modes),
        seeds=tuple(args.seeds),
        policy=args.policy,
        cases=tuple(args.cases or ()),
        budget=budget(args),
    )
    if args.resume and not args.out:
        raise ValueError("断点续跑需要指定 --out")
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    root = args.out or Path("reports") / f"{args.suite}-{args.policy}-{stamp}"
    report = await benchmark(experiment, root, settings, resume=args.resume, progress=progress)
    print("\n".join(report.markdown().splitlines()[: 6 + len(report.summaries)]))
    print("完整报告", root.resolve() / "README.md")
    return 0


async def doctor(settings: Settings) -> int:
    from webpilot.web.health import model_status

    ready = True
    print("Python", sys.version.split()[0])
    try:
        async with chromium(settings) as browser:
            print("Chromium", browser.version, "可用")
    except Error:
        ready = False
        print("Chromium 不可用，请执行 .venv/bin/playwright install chromium --only-shell")
    try:
        print("MiniWoB++", check_gym(TASKS))
    except ValueError as exc:
        print("可选评测环境", exc)
    if settings.model.local:
        state = await model_status(settings.model)
        message = {
            "online": "本机服务已列出配置模型",
            "loading": "本机模型正在加载，请稍后重试",
            "mismatch": "本机服务未列出该模型，请核对 WEBPILOT_MODEL",
            "unauthorized": "本机服务要求凭证，请检查 WEBPILOT_API_KEY",
            "configured": "本机服务未公开模型列表，尚未确认模型能否调用",
            "invalid": "模型列表格式不正确，请检查 WEBPILOT_BASE_URL",
            "offline": "本机模型未连接，仍可运行规则策略",
        }
        print(message[state], settings.model.model)
    else:
        print("已配置远程模型", settings.model.model, "，未发送探测请求")
    print("记录目录", settings.data_dir.resolve())
    return int(not ready)


def main() -> int:
    args = parser().parse_args()
    try:
        if args.command == "table":
            return table_command(args)
        if args.command == "preview":
            from webpilot.lab.preview import PreviewRequest, preview_goal

            goal = SCENARIOS[args.case].goal if args.case else args.goal
            preview = preview_goal(PreviewRequest(goal=goal))
            if args.json:
                print(preview.model_dump_json(indent=2, exclude_defaults=False))
            else:
                print(f"{preview.title} · 指令预览，未执行")
                for key, value in preview.fields.items():
                    print(f"  {key}　{value}")
                print(preview.note)
                if question := preview.clarification:
                    print(question.question)
                    for option in question.options:
                        print(f"  {option.label}  ·  {option.goal}")
                    print("以上仅为两种草稿，尚未执行。")
                if estimate := preview.estimate:
                    print(f"可选的只读草稿　{estimate.goal}")
            return 0 if preview.intent else 2
        if args.command == "replay":
            from webpilot.web.replay import offline_html
            from webpilot.web.trace import read_trace

            view, steps = read_trace(args.source)
            frames = sum(step.observation.preview is not None for step in steps)
            print(
                f"记录一致 · {view.status} · {len(steps)} 步 · {frames} 张截图 · "
                f"{view.metrics.replans} 次重规划 · {view.metrics.usage.tokens} Token"
            )
            if args.out:
                save_recording(args.out, offline_html(view, steps), False)
            if args.summary:
                from webpilot.web.summary import summary_html

                save_recording(args.summary, summary_html(view, steps), True)
                print("统计摘要", args.summary.resolve())
            return 0
        settings = Settings.load()
        if args.command == "serve":
            from webpilot.web.launcher import serve

            asyncio.run(
                serve(settings, args.port, startup=args.local_model, open_browser=args.open)
            )
            return 0
        if args.command == "list":
            for case in SCENARIOS.values():
                print(f"{case.id:<12} {case.goal}")
            print("\nMiniWoB++", " ".join(TASKS))
            print("MiniWoB++ 额外导航任务（需指定）", " ".join(PANEL_TASKS))
            return 0
        if args.command == "doctor":
            return asyncio.run(doctor(settings))
        if args.command == "gym":
            return asyncio.run(gym_one(args, settings))
        if args.command == "report":
            from webpilot.eval.report import Report
            from webpilot.web.replay import report_html

            reports = {}
            for source in args.directories:
                path = source / "report.json" if source.is_dir() else source
                key = path.parent.resolve().name
                if key in reports:
                    raise ValueError("报告目录名重复，请选择不同的报告目录")
                reports[key] = Report.model_validate_json(path.read_bytes())
            data = report_html(reports)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("xb") as output:
                output.write(data)
            print(f"已导出 {len(reports)} 份评测报告", args.out.resolve())
            return 0
        if args.command == "export":
            from webpilot.web.replay import export

            data = export(Journal(settings.data_dir), args.run_id, args.format)
            out = args.out or Path(
                "webpilot-summary.html"
                if args.format == "summary"
                else f"webpilot-{args.run_id[:10]}.{args.format}"
            )
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("xb") as target:
                target.write(data)
            print("已导出", out.resolve())
            return 0
        return asyncio.run(
            run_one(args, settings) if args.command == "run" else run_bench(args, settings)
        )
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("已停止", file=sys.stderr)
        return 130
    except MissingRun:
        print("找不到该任务，请使用完整任务编号", file=sys.stderr)
        return 1
    except ValidationError as exc:
        for item in exc.errors(include_input=False, include_url=False):
            print("参数错误", item["loc"], item["msg"], file=sys.stderr)
        return 2
    except (ValueError, RuntimeError, OSError, Error) as exc:
        print("无法完成任务", str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
