"""Check the logged-action replay independently of model availability."""

import importlib
from pathlib import Path

import pytest

from webpilot.config import Settings
from webpilot.models import Element, Observation

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.browser


async def test_replay_a_real_model_prefix_and_detect_drift(browser, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    replay = importlib.import_module("stop_replay")
    spec = replay.study.Spec.model_validate_json((replay.BASE / "settings.json").read_bytes())
    previous = [
        replay.study.Row.model_validate_json(line)
        for line in (replay.BASE / "records.jsonl").read_bytes().splitlines()
    ]
    (old,) = [
        r
        for r in previous
        if r.cell.seed == 4211 and r.cell.task == "cheapest" and r.cell.arm == "blocked"
    ]
    second = await replay.one(old, spec, browser, Settings())
    second = replay.Replay.model_validate_json(second.model_dump_json())
    score = second.score(old)
    assert score["old_steps"] == 11 and score["early_step"] == 2
    assert score["old_tail_calls"] == 10 and score["old_tail_tokens"] == 11285
    assert score["old_prevented"] == 4 and score["prevented"] == 0
    assert score["supported"] == 1 and not score["success"] and not score["commits"]
    first = old.trial.trace[0]
    duplicate = Observation(
        url="https://demo.invalid/",
        title=first.title,
        channels=first.channels,
        elements=[Element(id=i, name=first.element, role="button") for i in (1, 2)],
    )
    with pytest.raises(ValueError, match="唯一重定位"):
        replay.action(first, duplicate)
    bad = second.model_copy(deep=True)
    bad.row.trial.trace[0].element = "照明"
    with pytest.raises(ValueError, match="前缀"):
        bad.score(old)
    bad = second.model_copy(deep=True)
    bad.early.observation.text += "附加文字"
    with pytest.raises(ValueError, match="提前停止"):
        bad.score(old)
    second.row.trial.trace[-1].evidence_stop = False
    with pytest.raises(ValueError, match="前缀"):
        second.score(old)
