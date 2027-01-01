"""The one-click launcher must only stop models that it started itself."""

import asyncio
import os
import signal
import socket
import sys
from contextlib import suppress

import httpx
import pytest

from webpilot.config import ModelConfig, Settings
from webpilot.web.launcher import WEIGHTS, managed_model, usable


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def test_existing_service_must_report_the_requested_model():
    for payload, answer in [
        ({"data": [{"id": "qwen3-vl-4b"}]}, True),
        ({"data": [{"id": "other"}]}, False),
        ({}, False),
        ({"data": None}, False),
    ]:
        transport = httpx.MockTransport(lambda _, body=payload: httpx.Response(200, json=body))
        async with httpx.AsyncClient(
            base_url="http://testserver/v1/", transport=transport
        ) as client:
            assert await usable(client, "qwen3-vl-4b") is answer


async def test_optional_model_never_launches_for_external_endpoint():
    settings = Settings(model=ModelConfig(base_url="https://webpilot.invalid/v1"))
    async with managed_model(settings, "auto"):
        pass
    with pytest.raises(ValueError, match="本机"):
        async with managed_model(settings, "require"):
            pytest.fail("unexpected provider")


@pytest.mark.skipif(os.name != "posix", reason="The bundled launch script targets POSIX")
@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
async def test_stopping_web_server_cleans_up_its_child_and_port(tmp_path, signum):
    model_port = free_port()
    http_port = free_port()
    while http_port == model_port:
        http_port = free_port()
    (tmp_path / "scripts").mkdir()
    (tmp_path / ".models").mkdir()
    for file in WEIGHTS:
        (tmp_path / file).touch()
    start = tmp_path / "scripts" / "serve-model.sh"
    start.write_text('#!/bin/sh\nexec "$TEST_PYTHON" fixture.py\n')
    start.chmod(0o700)
    (tmp_path / "fixture.py").write_text("""
import json, os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = json.dumps({"data":[{"id":"qwen3-vl-4b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
server=HTTPServer(("127.0.0.1",int(os.environ["WEBPILOT_LLM_PORT"])),Handler)
Path("child.pid").write_text(str(os.getpid()))
try:
    server.serve_forever()
except KeyboardInterrupt:
    server.server_close()
""")
    env = {k: v for k, v in os.environ.items() if not k.startswith("WEBPILOT_")}
    env.update(
        TEST_PYTHON=sys.executable,
        LLAMA_SERVER=sys.executable,
        WEBPILOT_LLM_PORT=str(model_port),
        WEBPILOT_BASE_URL=f"http://127.0.0.1:{model_port}/v1",
    )
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "webpilot",
        "serve",
        "--port",
        str(http_port),
        "--local-model",
        "require",
        env=env,
        cwd=tmp_path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    child_file = tmp_path / "child.pid"
    try:
        async with asyncio.timeout(25), httpx.AsyncClient(timeout=1, trust_env=False) as client:
            while proc.returncode is None:
                try:
                    response = await client.get(f"http://127.0.0.1:{http_port}/api/health")
                    if response.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.12)
            else:
                pytest.fail((await proc.stdout.read()).decode())
            assert child_file.exists()
            pid = int(child_file.read_text())
            os.kill(pid, 0)
            proc.send_signal(signum)
            assert await proc.wait() == 0
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
            child_file.unlink()
            for port in [model_port, http_port]:
                with pytest.raises(httpx.HTTPError):
                    await client.get(f"http://127.0.0.1:{port}/api/health")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        if child_file.exists():
            with suppress(ProcessLookupError):
                os.kill(int(child_file.read_text()), signal.SIGTERM)


async def test_repeated_launch_opens_only_the_same_running_workspace(tmp_path):
    """Two separate CLI processes and a genuine HTTP listener, without opening a tab."""
    port = str(free_port())
    url = f"http://127.0.0.1:{port}/"
    data = tmp_path / "history"
    project = tmp_path / "项目 A"
    other = tmp_path / "项目 B"
    project.mkdir()
    other.mkdir()
    env = {key: val for key, val in os.environ.items() if not key.startswith("WEBPILOT_")}
    env.update(WEBPILOT_DATA_DIR=str(data), WEBPILOT_WEB_MODEL="0")
    cmd = ("serve", "--port", port)

    async def launch(cwd, *args):
        # Intercept only the final desktop action. No browser process should be spawned.
        script = """
import webbrowser
from webpilot.cli import main
webbrowser.open = lambda url, new: print("BROWSER", url, new) or True
raise SystemExit(main())
"""
        second = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            script,
            *cmd,
            *args,
            cwd=cwd,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            output, _ = await asyncio.wait_for(second.communicate(), timeout=10)
            return second.returncode, output.decode()
        finally:
            if second.returncode is None:
                second.kill()
                await second.wait()

    original = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "webpilot",
        *cmd,
        cwd=project,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        async with asyncio.timeout(40), httpx.AsyncClient(timeout=1, trust_env=False) as client:
            while original.returncode is None:
                try:
                    response = await client.get(url + "api/health")
                    if response.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.1)
            else:
                pytest.fail((await original.stdout.read()).decode())
            tag = response.headers["x-webpilot-instance"]
            assert len(tag) == 32 and tag not in response.text
            assert len(list(data.glob(f".workbench-*-{tag}.live"))) == 1
            rc, text = await launch(project, "--open", "--local-model", "auto")
            assert rc == 0 and "继续使用原来的配置" in text and f"BROWSER {url} 2" in text
            assert tag not in text
            for where, args in [
                (other, ("--open",)),
                (project, ()),
                (project, ("--open", "--local-model", "require")),
            ]:
                rc, text = await launch(where, *args)
                assert rc != 0 and "BROWSER" not in text and "工作台端口" in text
            again = await client.get(url + "api/health")
            assert again.headers["x-webpilot-instance"] == tag and original.returncode is None
            original.terminate()
            assert await original.wait() == 0
            assert not list(data.glob(".workbench-*.live"))
    finally:
        if original.returncode is None:
            original.kill()
            await original.wait()
