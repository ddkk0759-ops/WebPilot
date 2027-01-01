"""Start the local dashboard and optionally own a single llama.cpp child process."""

from __future__ import annotations

import asyncio
import errno
import os
import shutil
import signal
import socket
import sys
import threading
import webbrowser
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from types import FrameType
from typing import Literal

import httpx
import uvicorn

from webpilot.config import Settings
from webpilot.web.api import create_app
from webpilot.web.health import inspect_models
from webpilot.web.instance import HOST, same_dashboard

ModelStartup = Literal["off", "auto", "require"]
STARTUP_SECONDS = 60.0
WEIGHTS = (
    ".models/Qwen3VL-4B-Instruct-Q4_K_M.gguf",
    ".models/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf",
)


def local_assets() -> bool:
    binary = os.environ.get("LLAMA_SERVER") or ".local/llama-b13805/llama-server"
    return bool(
        os.access("scripts/serve-model.sh", os.X_OK)
        and all(Path(file).is_file() for file in WEIGHTS)
        and (os.access(binary, os.X_OK) or shutil.which("llama-server"))
    )


async def usable(client: httpx.AsyncClient, model: str) -> bool:
    """Only attach to an existing service if it advertises the requested alias."""
    return await inspect_models(client, model) == "online"


async def _stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    with suppress(ProcessLookupError):
        process.send_signal(signal.SIGINT)
    try:
        await asyncio.wait_for(process.wait(), timeout=8)
    except TimeoutError:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()


@contextmanager
def _shutdown(server: uvicorn.Server) -> Iterator[None]:
    """Keep SIGTERM/SIGHUP from bypassing child cleanup, including during model load."""
    runner = asyncio.current_task()
    if runner is None or threading.current_thread() is not threading.main_thread():
        yield
        return

    def stop(signum: int, frame: FrameType | None) -> None:
        if server.started:
            server.should_exit = True
        elif runner:
            runner.cancel()

    handled = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGHUP"):
        handled.append(signal.SIGHUP)
    saved = {sig: signal.signal(sig, stop) for sig in handled}
    try:
        yield
    finally:
        for sig, previous in saved.items():
            signal.signal(sig, previous)


async def _launch(port: int) -> asyncio.subprocess.Process:
    # Do not replace unrelated services or disclose the API key to the child.
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            raise RuntimeError(f"本机模型端口 {port} 已占用，未检测到目标模型") from None
    env = os.environ.copy()
    env.pop("WEBPILOT_API_KEY", None)
    env["WEBPILOT_LLM_PORT"] = str(port)
    print("正在载入本机多模态模型…", flush=True)
    task = asyncio.create_task(
        asyncio.create_subprocess_exec(
            "./scripts/serve-model.sh",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            stdin=asyncio.subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        )
    )
    # A shutdown signal may arrive while the OS is creating the child.
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with suppress(OSError):
            await _stop(await task)
        raise


async def _wait_ready(
    process: asyncio.subprocess.Process, client: httpx.AsyncClient, model: str
) -> None:
    try:
        async with asyncio.timeout(STARTUP_SECONDS):
            while process.returncode is None:
                if await usable(client, model):
                    print("本机多模态模型已就绪。", flush=True)
                    return
                await asyncio.sleep(0.5)
    except TimeoutError:
        raise RuntimeError("等待本机模型就绪超时，请检查内存和模型配置") from None
    raise RuntimeError("模型启动失败，可单独运行 ./scripts/serve-model.sh 检查日志")


@asynccontextmanager
async def managed_model(settings: Settings, startup: ModelStartup) -> AsyncIterator[None]:
    if startup == "off":
        yield
        return
    raw_port = os.environ.get("WEBPILOT_LLM_PORT", "8181")
    if not raw_port.isascii() or not raw_port.isdigit() or len(raw_port) > 5:
        raise ValueError("本机模型端口无效，请检查 WEBPILOT_LLM_PORT")
    port = int(raw_port)
    if not 1 <= port <= 65535:
        raise ValueError("本机模型端口无效，请检查 WEBPILOT_LLM_PORT")
    url = f"http://{HOST}:{port}/v1"
    if (
        not settings.enable_web_model
        or settings.model.base_url.rstrip("/") != url
        or settings.model.model != "qwen3-vl-4b"
        or settings.model.api_key
    ):
        if startup == "require":
            raise ValueError("自动启动需要默认的本机模型配置。自定义端点请独立启动后使用 serve")
        yield
        return
    process = None
    try:
        # Catch startup failures only. Exceptions from the dashboard must propagate.
        try:
            async with httpx.AsyncClient(
                base_url=url + "/", timeout=1.2, trust_env=False
            ) as client:
                if await usable(client, settings.model.model):
                    print("已连接现有本机模型，退出控制台时将保留该服务。", flush=True)
                elif local_assets():
                    process = await _launch(port)
                    await _wait_ready(process, client, settings.model.model)
                else:
                    raise RuntimeError("尚未安装模型或 llama-server，请按 README 中的步骤安装")
        except (OSError, RuntimeError) as exc:
            if startup == "require":
                raise
            if process is not None:
                await _stop(process)
                process = None
            print(f"{exc}。工作台仍可使用本地规则。", file=sys.stderr, flush=True)
        yield
    finally:
        if process is not None:
            await _stop(process)


async def _open(url: str) -> None:
    with suppress(webbrowser.Error, OSError):
        if await asyncio.to_thread(webbrowser.open, url, new=2):
            return
    print(f"未能自动打开浏览器，请手动访问 {url}", flush=True)


async def serve(
    settings: Settings,
    port: int,
    *,
    startup: ModelStartup = "off",
    open_browser: bool = False,
) -> None:
    if not 1 <= port <= 65535:
        raise ValueError("端口应在 1 到 65535 之间")
    url = f"http://{HOST}:{port}/"
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, port))
            # Reserve the listener even while the first process is loading the model.
            sock.listen()
        except OSError as exc:
            if (
                exc.errno == errno.EADDRINUSE
                and open_browser
                and startup != "require"
                and await same_dashboard(settings.data_dir, port)
            ):
                print(f"已找到本项目正在运行的工作台 {url}　继续使用原来的配置。", flush=True)
                await _open(url)
                return
            raise RuntimeError(f"工作台端口 {port} 不可用，请用 --port 指定其他端口") from exc
        config = uvicorn.Config(
            create_app(settings, dashboard_port=port),
            host=HOST,
            port=port,
            proxy_headers=False,
            access_log=False,
            ws="none",
            timeout_graceful_shutdown=5,
        )

        class DashboardServer(uvicorn.Server):
            async def startup(self, sockets: list[socket.socket] | None = None) -> None:
                await super().startup(sockets=sockets)
                if self.started:
                    print(f"WebPilot 工作台 {url}　按 Ctrl+C 停止。", flush=True)
                    if open_browser:
                        await _open(url)

        server = DashboardServer(config)
        with _shutdown(server):
            async with managed_model(settings, startup):
                await server.serve(sockets=[sock])
                if not server.started:
                    raise RuntimeError("工作台未能启动，请检查数据目录与依赖")
