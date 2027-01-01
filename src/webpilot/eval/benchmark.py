"""Run matched trials in a rotating order, checkpointing each verified result."""

from __future__ import annotations

import hashlib
import os
import platform
import warnings
from collections.abc import Callable
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import ValidationError

from webpilot.browser.session import chromium
from webpilot.config import Settings
from webpilot.eval.gym import check_gym, miniwob_path, run_gym
from webpilot.eval.miniwob import REVISION, expected_digest, fixture_digest
from webpilot.eval.report import Experiment, Manifest, Report, TraceCollector, Trial, summarize
from webpilot.models import Policy, RunRequest
from webpilot.runtime import run

Progress = Callable[[int, int, Trial], None]


def fingerprint_code() -> str:
    base = Path(__file__).parents[1]
    digest = hashlib.sha256()
    for source in sorted(base.rglob("*")):
        relative = source.relative_to(base)
        if relative.parts[0] in {"web", "storage.py", "service.py", "cli.py", "__main__.py"}:
            continue
        if source.suffix in {".py", ".js", ".css", ".html"}:
            digest.update(relative.as_posix().encode())
            digest.update(source.read_bytes())
    return digest.hexdigest()


def metadata(exp: Experiment, settings: Settings, browser_version: str = "") -> Manifest:
    runtime = {
        "python": platform.python_version(),
        "os": platform.system() + " " + platform.release(),
        "machine": platform.machine(),
        "playwright": version("playwright"),
        "chromium": browser_version,
        "webpilot": version("webpilot-agent"),
    }
    if exp.suite == "miniwob":
        pages = fixture_digest(miniwob_path(), exp.cases)
        runtime.update(
            browsergym=version("browsergym-core"),
            miniwob=REVISION if pages == expected_digest(exp.cases) else "custom",
            miniwob_sha256=pages,
            browsergym_miniwob=version("browsergym-miniwob"),
        )
    if exp.policy == Policy.MODEL:
        cfg = settings.model
        runtime.update(
            model=cfg.model,
            backend="local" if cfg.local else "remote",
            temperature="0",
            response_format=cfg.response_format,
            model_timeout=str(cfg.timeout_s),
            max_output=str(cfg.max_output),
            context_window=str(cfg.window or ""),
            input_price=str(cfg.input_price),
            output_price=str(cfg.output_price),
        )
    return Manifest(experiment=exp, runtime=runtime, fingerprint=fingerprint_code())


def completed_trials(directory: Path, manifest: Manifest, resume: bool) -> list[Trial]:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "manifest.json"
    checkpoint = directory / "trials.jsonl"
    if path.exists():
        if not resume:
            raise ValueError("目录已有评测记录，请换用新目录或指定 --resume")
        if Manifest.model_validate_json(path.read_bytes()) != manifest:
            raise ValueError("实验参数、代码或运行环境已变化，不能合并这两次记录")
    else:
        if any(directory.iterdir()):
            raise ValueError("评测输出目录必须为空")
        path.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")
    if not checkpoint.exists():
        return []
    # A shutdown may leave the final JSON object incomplete, or only lose its newline.
    content = checkpoint.read_bytes()
    *lines, tail = content.split(b"\n")
    rows = [Trial.model_validate_json(line) for line in lines]
    partial = False
    if tail:
        try:
            rows.append(Trial.model_validate_json(tail))
        except ValidationError as exc:
            err = exc.errors(include_input=False)[0]
            if err["type"] != "json_invalid" or "EOF while parsing" not in err["msg"]:
                raise
            partial = True
    plan = manifest.experiment.grid()
    if [row.key for row in rows] != plan[: len(rows)] or (partial and len(rows) == len(plan)):
        raise ValueError("中间记录与实验顺序不一致")
    for row in rows:
        row.verify_receipt_usage(manifest.experiment)
    if partial:
        with NamedTemporaryFile(
            dir=directory, prefix="trials.partial-", suffix=".bin", delete=False
        ) as file:
            backup = Path(file.name)
            file.write(tail)
            file.flush()
            os.fsync(file.fileno())
        warnings.warn(f"末条记录不完整，已备份到 {backup.name}，将重新执行该次试验", stacklevel=2)
        with checkpoint.open("r+b") as output:
            output.truncate(len(content) - len(tail))
    elif tail:
        with checkpoint.open("ab") as output:
            output.write(b"\n")
    return rows


async def benchmark(
    exp: Experiment,
    directory: Path,
    settings: Settings,
    *,
    resume: bool = False,
    progress: Progress | None = None,
) -> Report:
    if exp.suite == "miniwob":
        check_gym(exp.cases)
    async with AsyncExitStack() as stack:
        browser = (
            await stack.enter_async_context(chromium(settings)) if exp.suite == "lab" else None
        )
        manifest = metadata(exp, settings, browser.version if browser else "managed by BrowserGym")
        trials = completed_trials(directory, manifest, resume)
        plan = exp.grid()
        with (directory / "trials.jsonl").open("a", encoding="utf-8") as checkpoint:
            for seed, case, mode in plan[len(trials) :]:
                trace = TraceCollector(
                    record_usage=exp.suite == "lab" and exp.policy == Policy.MODEL
                )
                if exp.suite == "miniwob":
                    result = await run_gym(
                        case,
                        seed=seed,
                        mode=mode,
                        policy=exp.policy,
                        budget=exp.budget,
                        settings=settings,
                        events=trace,
                    )
                else:
                    request = RunRequest(
                        reuse_navigation=exp.reuse_navigation,
                        finish_from_receipt=exp.finish_from_receipt,
                        scenario=case,
                        seed=seed,
                        mode=mode,
                        policy=exp.policy,
                        budget=exp.budget,
                        record=False,
                    )
                    result = await run(request, settings=settings, browser=browser, events=trace)
                if result.error_code in {"model_unavailable", "browser_missing", "gym_worker"}:
                    raise RuntimeError(result.reason)
                trial = Trial(seed=seed, case=case, mode=mode, result=result, trace=trace.trace)
                checkpoint.write(trial.model_dump_json() + "\n")
                checkpoint.flush()
                os.fsync(checkpoint.fileno())
                trials.append(trial)
                if progress:
                    progress(len(trials), len(plan), trial)
    report = Report(
        manifest=manifest,
        finished_at=datetime.now(UTC),
        summaries=[summarize(mode, trials) for mode in exp.modes],
        trials=trials,
    )
    report.write(directory)
    return report
