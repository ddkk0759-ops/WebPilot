"""First-run guidance, using stub commands in a project with a non-ASCII path."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != "posix", reason="macOS / Linux launcher")


def executable(path, code):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nset -eu\n" + code + "\n")
    path.chmod(0o755)


@pytest.fixture
def start(tmp_path):
    root = tmp_path / "我的项目 A"
    home = tmp_path / "测试 用户"
    commands = home / ".local/bin"
    (root / "scripts").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "docs/index.html").write_text("demo")
    script = root / "scripts/start.sh"
    icon = root / "启动 WebPilot.command"
    shutil.copy(ROOT / "scripts/start.sh", script)
    shutil.copy(ROOT / icon.name, icon)
    executable(commands / "uname", 'echo "$PLATFORM"')
    executable(commands / "open", 'test -f "$1"; echo "OPEN $*"')
    executable(commands / "uv", 'echo "UV $*"; exit "$SYNC"')

    def run(*args, click=False, ready=False, platform="Darwin", sync=7, browser=0, serve=0):
        if ready:
            executable(
                root / ".venv/bin/python",
                """case "$*" in
  -c*) exit 0 ;;
  "-m playwright "*) echo "INSTALL $*"; exit "$BROWSER" ;;
  "-m webpilot doctor") echo CHECK ;;
  "-m webpilot serve "*) echo "SERVE $*"; exit "$SERVE" ;;
  *) exit 90 ;;
esac""",
            )
        return subprocess.run(
            [icon if click else script, *args],
            env={
                "PATH": "/bin:/usr/bin",
                "HOME": str(home),
                "PLATFORM": platform,
                "SYNC": str(sync),
                "SERVE": str(serve),
                "BROWSER": str(browser),
            },
            cwd=tmp_path,
            text=True,
            capture_output=True,
            timeout=6,
        )

    return run


def test_check_has_no_install_or_open_side_effects(start):
    assert "首次启动" in start("--help").stdout
    missing = start("--check")
    assert missing.returncode != 0 and "依赖尚未就绪" in missing.stderr
    assert not missing.stdout
    assert start("--open", "--check").returncode == 2
    ready = start("--check", ready=True)
    assert ready.returncode == 0 and ready.stdout.strip() == "CHECK"


def test_double_click_offers_the_local_demo_only_on_setup_failure(start):
    broken = start(click=True)
    assert broken.returncode == 7 and "UV sync --locked --no-dev" in broken.stdout
    assert "OPEN ./docs/index.html" in broken.stdout and "演示不会实际执行任务" in broken.stderr
    assert "OPEN" not in start(click=True, sync=130).stdout
    assert "OPEN" not in start("--open", platform="Linux").stdout
    assert "OPEN" not in start().stdout
    chromium = start(click=True, ready=True, browser=9)
    assert chromium.returncode == 9 and "OPEN ./docs/index.html" in chromium.stdout
    assert "浏览器安装未完成" in chromium.stderr and "SERVE" not in chromium.stdout
    stop = start(click=True, serve=1)
    assert "SERVE" in stop.stdout and "OPEN" not in stop.stdout


def test_ready_project_forwards_custom_port_and_skips_dependency_install(start):
    result = start("--port", "9841", "--local-model", "off", ready=True)
    assert result.returncode == 0 and "UV " not in result.stdout
    assert (
        "SERVE -m webpilot serve --local-model auto --port 9841 --local-model off" in result.stdout
    )
    assert "serve --local-model auto --open" in start(click=True).stdout


def test_launcher_prefers_the_open_project_to_an_old_pythonpath(tmp_path):
    root = tmp_path / "WebPilot 新副本"
    script = root / "scripts/start.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "scripts/start.sh", script)
    python = root / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    old = tmp_path / "旧副本/src"
    for location, identity in ((root / "src", "current"), (old, "old")):
        package = location / "webpilot"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (package / "cli.py").touch()
        (package / "__main__.py").write_text(f'print("{identity}")')
    # Another explicitly supplied dependency must still be available.
    (old / "uvicorn.py").touch()
    result = subprocess.run(
        [script, "--check"],
        cwd=tmp_path,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONPATH": str(old)},
        text=True,
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "current"
