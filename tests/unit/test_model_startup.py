"""Exercise startup failure paths without a model, a shared port, or external HTTP."""

import asyncio
import signal
import socket
import sys
from unittest.mock import AsyncMock

import pytest

from webpilot.config import ModelConfig, Settings
from webpilot.web import launcher


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setenv("WEBPILOT_LLM_PORT", "8181")
    monkeypatch.setattr(launcher, "usable", AsyncMock(return_value=False))
    monkeypatch.setattr(launcher, "local_assets", lambda: True)
    return Settings()


@pytest.mark.parametrize("port", ["zero", "-2", "65536", "0", "067890", ""])
async def test_model_port_has_an_actionable_error(monkeypatch, local, port):
    monkeypatch.setenv("WEBPILOT_LLM_PORT", port)
    with pytest.raises(ValueError, match="WEBPILOT_LLM_PORT"):
        async with launcher.managed_model(local, "require"):
            pytest.fail("invalid port")
    async with launcher.managed_model(local, "off"):
        pass
    launcher.usable.assert_not_awaited()


async def test_optional_port_conflict_keeps_rules_and_leaves_other_listener(monkeypatch, capsys):
    monkeypatch.setattr(launcher, "usable", AsyncMock(return_value=False))
    monkeypatch.setattr(launcher, "local_assets", lambda: True)
    spawn = AsyncMock()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        monkeypatch.setenv("WEBPILOT_LLM_PORT", str(port))
        settings = Settings(model=ModelConfig(base_url=f"http://127.0.0.1:{port}/v1"))
        async with launcher.managed_model(settings, "auto"):
            assert "本地规则" in capsys.readouterr().err
        with pytest.raises(RuntimeError, match="已占用"):
            async with launcher.managed_model(settings, "require"):
                pytest.fail("occupied port")
        # Prove the same port still accepts a connection on Linux and macOS.
        other.setblocking(False)
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(3), asyncio.TaskGroup() as group:
            with socket.socket() as client:
                client.setblocking(False)
                ready = group.create_task(loop.sock_accept(other))
                await loop.sock_connect(client, ("127.0.0.1", port))
                connection, address = await ready
                with connection:
                    assert address == client.getsockname()
    spawn.assert_not_awaited()


async def test_existing_model_gets_no_stop_or_launch(monkeypatch, local):
    launch = AsyncMock()
    stop = AsyncMock()
    monkeypatch.setattr(launcher, "usable", AsyncMock(return_value=True))
    monkeypatch.setattr(launcher, "_launch", launch)
    monkeypatch.setattr(launcher, "_stop", stop)
    async with launcher.managed_model(local, "require"):
        pass
    launch.assert_not_awaited()
    stop.assert_not_awaited()


async def test_auto_never_hides_an_error_raised_by_the_workbench(monkeypatch, local, capsys):
    monkeypatch.setattr(launcher, "local_assets", lambda: False)
    with pytest.raises(RuntimeError, match="未安装"):
        async with launcher.managed_model(local, "require"):
            pytest.fail("unavailable")
    with pytest.raises(RuntimeError, match="failure in workbench"):
        async with launcher.managed_model(local, "auto"):
            raise RuntimeError("failure in workbench")
    assert "本地规则" in capsys.readouterr().err


class Child:
    def __init__(self, code=None):
        self.returncode = code
        self.signals = []

    def send_signal(self, sig):
        self.signals.append(sig)
        self.returncode = 0

    async def wait(self):
        return self.returncode


@pytest.mark.parametrize("required", [True, False])
async def test_slow_child_stopped_even_when_rules_are_available(monkeypatch, local, required):
    child = Child()
    monkeypatch.setattr(launcher, "_launch", AsyncMock(return_value=child))
    monkeypatch.setattr(launcher, "STARTUP_SECONDS", 0.001)
    if required:
        with pytest.raises(RuntimeError, match="超时"):
            async with launcher.managed_model(local, "require"):
                pytest.fail("model did not start")
    else:
        async with launcher.managed_model(local, "auto"):
            assert child.returncode == 0
    assert child.signals == [signal.SIGINT]


async def test_child_success_and_early_failure(monkeypatch, local):
    child = Child()
    monkeypatch.setattr(launcher, "_launch", AsyncMock(return_value=child))
    launcher.usable.side_effect = [False, True, False]
    async with launcher.managed_model(local, "auto"):
        assert child.returncode is None
    assert child.signals == [signal.SIGINT]
    restart = Child(2)
    monkeypatch.setattr(launcher, "_launch", AsyncMock(return_value=restart))
    with pytest.raises(RuntimeError, match="启动失败"):
        async with launcher.managed_model(local, "require"):
            pytest.fail("model exited")
    assert restart.signals == []


async def test_cancellation_while_creating_child_reaps_it(monkeypatch):
    started, complete = asyncio.Event(), asyncio.Event()
    child = Child()

    async def spawn(*args, **kwargs):
        assert "WEBPILOT_API_KEY" not in kwargs["env"]
        assert kwargs["start_new_session"]
        started.set()
        await complete.wait()
        return child

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    monkeypatch.setenv("WEBPILOT_API_KEY", "must-never-reach-llama")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    launch = asyncio.create_task(launcher._launch(port))
    await asyncio.wait_for(started.wait(), timeout=5)
    launch.cancel()
    complete.set()
    with pytest.raises(asyncio.CancelledError):
        await launch
    assert child.signals == [signal.SIGINT]


def test_local_asset_check_requires_both_weights(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LLAMA_SERVER", sys.executable)
    (tmp_path / "scripts").mkdir()
    script = tmp_path / "scripts/serve-model.sh"
    script.touch(mode=0o755)
    (tmp_path / ".models").mkdir()
    for target in launcher.WEIGHTS:
        assert not launcher.local_assets()
        (tmp_path / target).touch()
    assert launcher.local_assets()


async def test_dashboard_does_not_claim_a_used_port(local):
    with pytest.raises(ValueError, match="端口"):
        await launcher.serve(local, 0)
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        with pytest.raises(RuntimeError, match="--port"):
            await launcher.serve(local, other.getsockname()[1], startup="require")
    launcher.usable.assert_not_awaited()
