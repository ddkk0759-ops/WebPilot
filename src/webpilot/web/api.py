"""Loopback-only control plane for isolated lab tasks."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi import Path as ApiPath
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from webpilot import __version__
from webpilot.config import Settings
from webpilot.lab.preview import Preview, PreviewRequest, preview_goal
from webpilot.lab.scenarios import SCENARIOS, Scenario
from webpilot.models import Mode, RunRequest, Status, Step
from webpilot.service import (
    Approval,
    Busy,
    Command,
    GymInfo,
    HistoryEntry,
    Live,
    Manager,
    ReviewGoal,
    gym_info,
)
from webpilot.storage import Conflict, MissingRun, RunView
from webpilot.web.health import model_status
from webpilot.web.instance import HEADER as INSTANCE_HEADER
from webpilot.web.instance import registered
from webpilot.web.reliability import bundled_page
from webpilot.web.replay import export
from webpilot.web.reports import reports_router

STATIC = Path(__file__).with_name("static")
RunId = Annotated[str, ApiPath(pattern=r"^[0-9a-f]{32}$")]


def create_app(
    settings: Settings | None = None,
    *,
    report_dir: Path | None = None,
    dashboard_port: int | None = None,
) -> FastAPI:
    config = settings or Settings.load()
    reports = report_dir or Path("reports")
    experiment = bundled_page(reports)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        manager = Manager(config)
        app.state.manager = manager
        try:
            with registered(config.data_dir, dashboard_port) as label:
                app.state.dashboard_label = label
                yield
        finally:
            await manager.close()

    app = FastAPI(title="WebPilot", version=__version__, lifespan=lifespan, redoc_url=None)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost"],
        www_redirect=False,
    )

    def manager() -> Manager:
        result: Manager = app.state.manager
        return result

    @app.middleware("http")
    async def boundary(request: Request, call_next: Any) -> Response:
        expected = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD"}:
            if origin and origin != f"{request.url.scheme}://{expected}":
                return JSONResponse({"detail": "请求来源不匹配"}, status_code=403)
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "拒绝跨站请求"}, status_code=403)
            # Fixed-size JSON is the only payload this local UI needs. Disallow
            # streaming bodies so the parser never receives an unbounded input.
            if "transfer-encoding" in request.headers or (
                (
                    request.url.path in {"/api/runs", "/api/lab/preview"}
                    or request.url.path.endswith("/approve")
                )
                and request.method == "POST"
                and "content-length" not in request.headers
            ):
                return JSONResponse({"detail": "请提供固定的请求体长度"}, status_code=411)
            length = request.headers.get("content-length", "0")
            if not length.isdecimal() or len(length) > 8 or int(length) > 32768:
                return JSONResponse({"detail": "请求过大"}, status_code=413)
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path != "/docs":
            policy = (
                "default-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                "object-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'"
            )
            if experiment and request.url.path == "/reliability":
                policy += f"; script-src '{experiment.script}'; form-action 'none'"
            response.headers["Content-Security-Policy"] = policy
        response.headers["Cache-Control"] = (
            "no-store" if request.url.path.startswith("/api/") else "no-cache"
        )
        return response

    @app.exception_handler(MissingRun)
    async def missing(request: Request, exc: MissingRun) -> JSONResponse:
        return JSONResponse({"detail": "未找到任务"}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(request: Request, exc: Conflict) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=429 if isinstance(exc, Busy) else 409)

    @app.get("/", include_in_schema=False)
    async def home() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/reliability", include_in_schema=False)
    async def reliability() -> Response:
        if not experiment:
            raise HTTPException(status_code=404, detail="当前目录没有配套的可靠性实验页")
        return Response(experiment.content, media_type="text/html")

    @app.get("/api/health")
    async def health(response: Response) -> dict[str, Any]:
        if label := app.state.dashboard_label:
            response.headers[INSTANCE_HEADER] = label
        return {
            "status": "ok",
            "version": __version__,
            "busy": len(manager().jobs),
            "concurrency": config.concurrency,
        }

    @app.get("/api/config")
    async def client_config() -> dict[str, Any]:
        return {
            "model": config.model.model,
            "model_enabled": config.enable_web_model,
            "model_local": config.model.local,
            "reliability": experiment is not None,
            "idempotent_submissions": True,
            "submission_lookup": True,
            "confirm_writes": True,
            "finish_from_receipt": True,
            "summary_export": True,
            "modes": [m.value for m in Mode],
            "version": __version__,
        }

    @app.get("/api/model")
    async def model_info() -> dict[str, str]:
        if not config.enable_web_model:
            return {"status": "disabled"}
        return {"status": await model_status(config.model)}

    @app.get("/api/scenarios")
    async def scenarios() -> list[Scenario]:
        return list(SCENARIOS.values())

    @app.get("/api/gym")
    def gym_status() -> GymInfo:
        return gym_info()

    @app.post("/api/lab/preview")
    async def preview(request: PreviewRequest) -> Preview:
        """预览实验商城的指令理解和允许操作，不创建任务。"""
        return preview_goal(request)

    @app.post("/api/runs", status_code=202, response_model=RunView)
    async def create(
        request: RunRequest, idempotency_key: Annotated[list[str] | None, Header()] = None
    ) -> RunView | JSONResponse:
        if idempotency_key is not None and len(idempotency_key) != 1:
            raise HTTPException(422, "请只提供一个 Idempotency-Key")
        try:
            return manager().submit(
                request, idempotency_key=idempotency_key[0] if idempotency_key else None
            )
        except ReviewGoal as exc:
            # The proposal is computed entirely from the rejected request. No
            # submission key, browser, queue slot or model call is consumed.
            review = preview_goal(PreviewRequest(goal=request.goal))
            return JSONResponse(
                status_code=422,
                content={"detail": str(exc), "review": review.model_dump(mode="json")},
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/submissions")
    async def lookup(
        idempotency_key: Annotated[list[str], Header()],
    ) -> dict[str, str | None]:
        if len(idempotency_key) != 1:
            raise HTTPException(422, "请只提供一个 Idempotency-Key")
        try:
            return {"id": manager().journal.submission_id(idempotency_key[0])}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/runs")
    async def recent(
        limit: int = Query(40, ge=1, le=100),
        offset: int = Query(0, ge=0, le=2_147_483_647),
        q: str = Query("", max_length=1200),
        status: Status | None = None,
        needs_review: bool = False,
        awaiting_approval: bool = False,
    ) -> list[HistoryEntry]:
        return manager().history(limit, offset, q, status, needs_review, awaiting_approval)

    @app.get("/api/runs/{uid}")
    async def get(uid: RunId) -> Live:
        return manager().live(uid)

    @app.get("/api/runs/{uid}/steps")
    async def steps(uid: RunId, after: int = Query(0, ge=0, le=100)) -> list[Step]:
        manager().journal.get(uid)
        return manager().journal.steps(uid, after)

    @app.get("/api/runs/{uid}/frames/{index}")
    async def frame(uid: RunId, index: Annotated[int, ApiPath(ge=1, le=100)]) -> Response:
        image = manager().frame(uid, index)
        if not image:
            raise HTTPException(404, "本步未保存截图")
        return Response(content=image, media_type="image/jpeg")

    @app.post("/api/runs/{uid}/approve")
    async def approve(uid: RunId, approval: Approval) -> RunView:
        return manager().approve(uid, approval)

    @app.post("/api/runs/{uid}/{command}")
    async def control(uid: RunId, command: Command) -> RunView:
        return await manager().control(uid, command)

    @app.get("/api/runs/{uid}/events")
    async def events(uid: RunId) -> StreamingResponse:
        service = manager()
        service.journal.get(uid)

        async def stream() -> AsyncIterator[str]:
            async with service.watch(uid) as signal:
                while True:
                    signal.clear()
                    try:
                        snapshot = service.live(uid)
                    except MissingRun:
                        yield "event: removed\ndata: {}\n\n"
                        break
                    yield f"data: {snapshot.model_dump_json()}\n\n"
                    if snapshot.run.status.terminal:
                        break
                    try:
                        await asyncio.wait_for(signal.wait(), 12 if uid in service.jobs else 1)
                    except TimeoutError:
                        yield ": keep-alive\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no"},
        )

    @app.get("/api/runs/{uid}/export")
    async def download(uid: RunId) -> Response:
        data = await asyncio.to_thread(export, manager().journal, uid, "zip")
        return Response(
            data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="webpilot-{uid[:10]}.zip"'},
        )

    @app.get("/api/runs/{uid}/replay")
    async def replay(uid: RunId) -> Response:
        data = await asyncio.to_thread(export, manager().journal, uid, "html")
        return Response(
            data,
            media_type="text/html",
            headers={"Content-Disposition": f'attachment; filename="webpilot-{uid[:10]}.html"'},
        )

    @app.get("/api/runs/{uid}/summary")
    async def summary(uid: RunId, download: bool = False) -> Response:
        try:
            data = await asyncio.to_thread(export, manager().journal, uid, "summary")
        except ValueError as exc:
            raise Conflict("统计记录不一致，未导出摘要。请回到工作台核对。") from exc
        disposition = "attachment" if download else "inline"
        return Response(
            data,
            media_type="text/html",
            headers={"Content-Disposition": f'{disposition}; filename="webpilot-summary.html"'},
        )

    @app.delete("/api/runs/{uid}", status_code=204)
    async def delete(uid: RunId) -> Response:
        manager().journal.delete(uid)
        return Response(status_code=204)

    app.include_router(reports_router(reports))
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
