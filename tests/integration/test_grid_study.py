"""Exercise both starting conditions through Chromium and the real planner serializer."""

import importlib
import json
from pathlib import Path

import httpx
import pytest

from webpilot.config import ModelConfig

pytestmark = pytest.mark.browser
SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.mark.parametrize("start", ["live", "neighbor"])
async def test_only_real_decisions_are_charged_and_recovery_is_visible(browser, monkeypatch, start):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    study = importlib.import_module("grid_study")
    scoring = importlib.import_module("grid_results")
    q = study.questions("development")[0]
    payloads = []
    values = iter([q.neighbor, q.answer] if start == "live" else [q.answer])

    async def endpoint(request):
        assert request.url == "http://127.0.0.1:8181/v1/chat/completions"
        payloads.append(json.loads(request.content))
        reply = json.dumps(
            {"intent": "回答表格问题", "tool": "finish", "value": next(values)}, ensure_ascii=False
        )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": reply}}],
                "usage": {"prompt_tokens": 700, "completion_tokens": 40},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(endpoint)) as client:
        row = await study.measure(browser, q, start, ModelConfig(), client)

    assert scoring.success(row, q)
    assert [m.outcome for m in row.moves] == ["verification_failed", "verified"]
    assert [m.replan for m in row.moves] == [True, False]
    assert row.moves[0].position is None and row.moves[1].position == (1, 2, 2)
    calls = 1 + int(start == "live")
    assert row.usage.calls == len(payloads) == calls
    assert row.usage.tokens == 740 * calls and not row.usage.estimated
    assert row.moves[0].usage.calls == int(start == "live")
    assert row.moves[1].usage.calls == 1
    last = json.dumps(payloads[-1], ensure_ascii=False)
    assert "回答与所选字段不一致" in last
    assert "verify_field" not in last and "field_evidence" not in last
    assert "expected" not in last and "neighbor" not in last
    assert all(p["temperature"] == 0 for p in payloads)
    assert scoring.Trial.model_validate_json(row.model_dump_json()) == row

    inputs = importlib.import_module("grid_inputs")
    system, rebuilt = await inputs.capture(browser, q, start, ModelConfig())
    first = row.moves[int(start == "neighbor")]
    assert (rebuilt.id, rebuilt.start) == (row.id, start)
    assert system == payloads[0]["messages"][0]["content"]
    assert study.digest(rebuilt.context) == first.context
    assert bool(rebuilt.image) == bool(first.image) == (start == "neighbor")
    assert "data:image" not in rebuilt.model_dump_json()
