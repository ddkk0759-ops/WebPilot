import io
import json
import re
import sqlite3
import zipfile

import pytest
from pydantic import SecretStr

from webpilot.config import ModelConfig
from webpilot.models import Metrics, Observation, Outcome, RunRequest, Status, Step
from webpilot.storage import Conflict, Journal
from webpilot.web.replay import export


def test_export_escaping_provenance_and_missing_frame(tmp_path):
    store = Journal(tmp_path)
    config = ModelConfig(
        base_url="https://private-endpoint.invalid/v1",
        model="test-multimodal",
        api_key=SecretStr("sample-secret"),
    )
    sample = "</script><strong>Example & details</strong>"
    request = RunRequest(goal=sample, policy="model", record=False)
    view = store.create(request, model=config)
    assert view.profile.model == config.model and view.profile.local is False
    store.transition(view.id, Status.RUNNING)
    with pytest.raises(Conflict, match="结束"):
        export(store, view.id, "html")
    step = Step(
        index=1,
        observation=Observation(url="https://test.invalid", title=sample, text=sample),
        decision=None,
        outcome=Outcome(ok=False, detail="无动作"),
        context_chars=100,
        elapsed_ms=1,
        observe_ms=1,
        plan_ms=0,
        execute_ms=0,
    )
    store.append(view.id, step, Metrics(steps=1))
    store.abort(view.id)
    html = export(store, view.id, "html").decode()
    assert sample not in html
    assert "private-endpoint" not in html and "sample-secret" not in html
    assert "connect-src 'none'" in html
    match = re.search(r'<script type="application/json" id="record">(.+?)</script>', html, re.S)
    data = json.loads(match[1])
    assert data["run"]["request"]["goal"] == sample
    assert data["steps"][0]["frame"] is None
    with zipfile.ZipFile(io.BytesIO(export(store, view.id, "zip"))) as zipped:
        assert set(zipped.namelist()) == {"run.json", "trace.jsonl"}
        assert json.loads(zipped.read("trace.jsonl"))["observation"]["text"] == sample


def test_older_journals_remain_readable_without_fabricating_provenance(tmp_path):
    store = Journal(tmp_path)
    view = store.create(RunRequest(goal="旧记录"))
    store.abort(view.id)
    if sqlite3.sqlite_version_info < (3, 35, 0):
        pytest.skip("test fixture needs DROP COLUMN")
    with store.connect() as db:
        db.execute("ALTER TABLE runs DROP COLUMN profile")
    fresh = Journal(tmp_path)
    assert fresh.get(view.id).profile is None
    new = fresh.create(RunRequest(goal="新记录"))
    assert new.profile.version and new.profile.model is None
