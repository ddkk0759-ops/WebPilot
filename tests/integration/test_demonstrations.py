"""The exercise deliberately injects four faults into real Playwright actions."""

import importlib
from pathlib import Path

import pytest

from webpilot.models import Status

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.mark.browser
async def test_exercise_generates_verified_offline_replay_without_overwrite(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    demo = importlib.import_module("recovery_demo")
    file = tmp_path / "exercise.html"
    result = await demo.exercise(file)
    assert result.status == Status.SUCCEEDED and result.check.independent
    assert result.metrics.usage.calls == 0
    assert result.metrics.steps == 8 and result.metrics.relocations == 1
    assert result.metrics.loops == 1 and result.metrics.replans == 3
    content = file.read_text()
    assert "data:image/jpeg" in content
    assert "QY-1042" in content and "verification_failed" in content
    with pytest.raises(FileExistsError):
        await demo.exercise(file)
    assert file.read_text() == content
