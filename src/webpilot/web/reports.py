"""Validated local reports and read-only progress of unfinished experiments."""

import re
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response
from fastapi import Path as ApiPath
from fastapi.responses import FileResponse

from webpilot.eval.report import Manifest, Report, Suite, Summary, Trial
from webpilot.models import Mode, Policy, Schema
from webpilot.web.replay import REPORT_NAME, report_html

ReportId = Annotated[str, ApiPath(pattern=REPORT_NAME)]


class ReportInfo(Schema):
    id: str
    manifest: Manifest
    finished_at: datetime
    summaries: list[Summary]


class CheckpointInfo(Schema):
    """No answers, raw prompts, speculative completion time or partial success rate."""

    id: str
    suite: Suite
    policy: Policy
    total: int
    completed: int
    updated_at: datetime
    last_case: str | None
    last_mode: Mode | None
    last_seed: int | None
    pending_line: bool


@lru_cache(maxsize=24)
def _progress(directory: Path, manifest_ns: int, rows_ns: int, byte_count: int) -> CheckpointInfo:
    """Read a bounded snapshot. Ignore an in-flight tail and never edit a checkpoint."""
    manifest = Manifest.model_validate_json((directory / "manifest.json").read_bytes())
    exp = manifest.experiment
    total = len(exp.seeds) * len(exp.cases) * len(exp.modes)
    if total > 100_000:
        raise ValueError("评测计划超出工作台进度预览范围")
    count = 0
    last = None
    partial = False
    if byte_count:
        grid = exp.grid()
        with (directory / "trials.jsonl").open("rb") as stream:
            remaining = byte_count
            while remaining:
                chunk = stream.readline(remaining)
                if not chunk:
                    raise ValueError("检查点发生变化")
                remaining -= len(chunk)
                if not chunk.endswith(b"\n"):
                    partial = True
                    break
                row = Trial.model_validate_json(chunk)
                if count >= total or row.key != grid[count] or not row.result.status.terminal:
                    raise ValueError("评测记录顺序或终态异常")
                count += 1
                last = row
    return CheckpointInfo(
        id=directory.name,
        suite=exp.suite,
        policy=exp.policy,
        completed=count,
        total=total,
        updated_at=datetime.fromtimestamp((rows_ns or manifest_ns) / 1e9, UTC),
        last_case=last.case if last else None,
        last_seed=last.seed if last else None,
        last_mode=last.mode if last else None,
        pending_line=partial,
    )


def preview_progress(source: Path) -> CheckpointInfo | None:
    base = source.parent
    data = base / "trials.jsonl"
    if (
        not re.fullmatch(REPORT_NAME, base.name)
        or source.resolve() != source
        or not source.is_file()
        or data.is_symlink()
        or (base / "report.json").exists()
    ):
        return None
    meta = source.stat()
    rows = data.stat() if data.is_file() else None
    if meta.st_size > 256 * 1024 or (rows and rows.st_size > 32 * 1024 * 1024):
        return None
    return _progress(
        base, meta.st_mtime_ns, rows.st_mtime_ns if rows else 0, rows.st_size if rows else 0
    )


@lru_cache(maxsize=8)
def load_report(source: Path, modified: int) -> Report:
    return Report.model_validate_json(source.read_bytes())


def reports_router(directory: Path) -> APIRouter:
    root = directory.resolve()
    router = APIRouter(prefix="/api/reports", tags=["评测"])

    def find(name: str) -> Report:
        source = root / name / "report.json"
        if (
            not re.fullmatch(REPORT_NAME, name)
            or source.resolve() != source
            or not source.is_file()
        ):
            raise HTTPException(404, "未找到完整报告")
        try:
            return load_report(source, source.stat().st_mtime_ns)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "报告读取或一致性检查失败") from exc

    @router.get("")
    def index() -> list[ReportInfo]:
        items = []
        for path in root.glob("*/report.json"):
            name = path.parent.name
            try:
                report = find(name)
            except HTTPException:
                continue
            items.append(
                ReportInfo(
                    id=name,
                    manifest=report.manifest,
                    finished_at=report.finished_at,
                    summaries=report.summaries,
                )
            )
        return sorted(items, key=lambda item: item.finished_at, reverse=True)

    @router.get("/progress/checkpoints")
    def checkpoints() -> list[CheckpointInfo]:
        items = []
        for source in root.glob("*/manifest.json"):
            try:
                if state := preview_progress(source):
                    items.append(state)
            except (OSError, ValueError, OverflowError, RuntimeError):
                continue
        return sorted(items, key=lambda item: item.updated_at, reverse=True)

    @router.get("/{name}")
    def data(name: ReportId) -> Report:
        return find(name)

    @router.get("/{name}/download/{format_name}")
    def download(name: ReportId, format_name: Literal["csv", "json", "md", "html"]) -> Response:
        report = find(name)
        if format_name == "html":
            return Response(
                report_html({name: report}),
                media_type="text/html",
                headers={"Content-Disposition": f'attachment; filename="webpilot-{name}.html"'},
            )
        filename = {"csv": "runs.csv", "json": "report.json", "md": "README.md"}[format_name]
        path = root / name / filename
        if path.resolve() != path or not path.is_file():
            raise HTTPException(404, "文件未生成")
        return FileResponse(path, filename=f"webpilot-{name}.{format_name}")

    return router
