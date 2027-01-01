import asyncio
import io
import json
import zipfile
from datetime import UTC, datetime

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr

from webpilot.config import ModelConfig, Settings
from webpilot.eval.report import Experiment, Manifest, Report, Trial, summarize
from webpilot.models import Check, Metrics, Mode, RunResult, Status
from webpilot.web.api import create_app


@pytest_asyncio.fixture
async def client(tmp_path):
    config = Settings(
        data_dir=tmp_path / "state",
        queue_size=2,
        concurrency=1,
        enable_web_model=False,
        model=ModelConfig(api_key=SecretStr("testsecret"), base_url="https://hidden.invalid/v1"),
    )
    app = create_app(config, report_dir=tmp_path / "results")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as http,
    ):
        yield http


async def until(client, url, predicate):
    async with asyncio.timeout(20):
        while True:
            response = await client.get(url)
            response.raise_for_status()
            view = response.json()["run"]
            if predicate(view):
                return view
            await asyncio.sleep(0.04)


async def test_http_boundary_and_invalid_inputs_do_not_create_runs(client):
    home = await client.get("/")
    assert home.status_code == 200 and "WebPilot" in home.text
    assert "frame-ancestors 'none'" in home.headers["content-security-policy"]
    assert home.headers["x-frame-options"] == "DENY"
    cfg = await client.get("/api/config")
    assert cfg.json()["finish_from_receipt"] is True
    for policy in ("local", "model"):
        refused = await client.post(
            "/api/runs", json={"goal": "我提供了 QY-1042，请别查询", "policy": policy}
        )
        assert refused.status_code == 422 and "未发起订单查询" in refused.json()["detail"]
        assert refused.json()["review"]["operations"] == [] and "QY-1042" not in refused.text
    assert "testsecret" not in cfg.text and "hidden.invalid" not in cfg.text
    assert not cfg.json()["reliability"]
    assert (await client.get("/reliability")).status_code == 404
    assert cfg.headers["cache-control"] == "no-store"
    assert (await client.get("/api/model")).json() == {"status": "disabled"}
    assert (await client.get("/api/scenarios")).status_code == 200
    assert (await client.get("/api/runs/not-an-id")).status_code == 422
    assert (await client.get("/api/runs/" + "0" * 32)).status_code == 404
    assert (
        await client.get("/api/health", headers={"host": "untrusted.invalid"})
    ).status_code == 400
    for headers in ({"origin": "https://untrusted.invalid"}, {"sec-fetch-site": "cross-site"}):
        response = await client.post("/api/runs", json={"scenario": "booking"}, headers=headers)
        assert response.status_code == 403
    assert (await client.post("/api/runs", content=b" " * 32769)).status_code == 413

    async def stream_body():
        yield b'{"scenario":"lantern"}'

    assert (await client.post("/api/runs", content=stream_body())).status_code == 411
    for body in [
        {"scenario": "unknown"},
        {"scenario": "blue", "mode": "vision"},
        {"scenario": "coupon", "goal": "wrong goal"},
        {"goal": "未定义的复杂指令"},
        {"goal": "foo", "start_url": "https://webpilot.invalid", "policy": "model"},
        {"policy": "model", "scenario": "tracking"},
        {"scenario": "booking", "unknown": True},
        {"scenario": "color", "budget": {"steps": 0}},
        {"scenario": "compare", "pace_ms": 5000},
    ]:
        assert (await client.post("/api/runs", json=body)).status_code == 422
    assert (await client.get("/api/runs")).json() == []


async def test_refused_draft_includes_matching_review_but_consumes_no_submission(client):
    headers = {"Idempotency-Key": "4" * 32}
    for goal, key in (
        ("加购两件青湖水壶，250元以内", "clarification"),
        ("先告诉我价格，再加购两件青湖水壶", "estimate"),
        ("预约周日山野观星，人数", "note"),
    ):
        response = await client.post("/api/runs", headers=headers, json={"goal": goal})
        assert response.status_code == 422
        preview = (await client.post("/api/lab/preview", json={"goal": goal})).json()
        assert response.json()["review"] == preview and preview[key] and not preview["operations"]
        assert (await client.get("/api/submissions", headers=headers)).json() == {"id": None}
    malformed = await client.post("/api/runs", json={"goal": ""})
    assert malformed.status_code == 422 and "review" not in malformed.json()
    assert (await client.get("/api/runs")).json() == []


@pytest.mark.browser
async def test_api_pause_step_resume_sse_replay_and_delete(client):
    response = await client.post("/api/runs", json={"scenario": "booking", "pace_ms": 450})
    assert response.status_code == 202 and response.json()["status"] == "queued"
    uid = response.json()["id"]
    path = "/api/runs/" + uid
    await until(client, path, lambda item: item["metrics"]["steps"] == 1)
    paused = (await client.post(path + "/pause")).json()
    assert paused["status"] == "paused"
    before = paused["metrics"]["steps"]
    assert (await client.post(path + "/pause")).status_code == 409
    assert (await client.get(path + "/export")).status_code == 409
    assert (await client.get(path + "/summary")).status_code == 409
    assert (await client.delete(path)).status_code == 409
    assert (await client.post(path + "/step")).json()["status"] == "running"
    view = await until(client, path, lambda item: item["status"] == "paused")
    assert view["metrics"]["steps"] == before + 1
    assert (await client.post(path + "/resume")).json()["status"] == "running"
    async with asyncio.timeout(30):
        events = await client.get(path + "/events")
    assert events.status_code == 200 and events.headers["content-type"].startswith(
        "text/event-stream"
    )
    payloads = [json.loads(row[5:]) for row in events.text.splitlines() if row.startswith("data:")]
    versions = [item["run"]["revision"] for item in payloads]
    assert len(payloads) >= 3 and versions == sorted(versions)
    result = payloads[-1]["run"]
    assert result["status"] == "succeeded" and result["result"]["check"]["independent"]
    assert payloads[-1]["pending"] is None and result["metrics"]["replans"] == 1
    assert (await client.post(path + "/cancel")).status_code == 409
    steps = (await client.get(path + "/steps")).json()
    assert len(steps) == result["metrics"]["steps"]
    assert (await client.get(path + "/steps?after=1")).json() == steps[1:]
    frame = await client.get(steps[0]["frame"])
    assert frame.headers["content-type"] == "image/jpeg" and frame.content.startswith(b"\xff\xd8")
    preview = await client.get(path + "/summary")
    assert preview.status_code == 200 and "no-store" in preview.headers["cache-control"]
    assert preview.headers["content-disposition"] == 'inline; filename="webpilot-summary.html"'
    assert preview.headers["referrer-policy"] == "no-referrer"
    assert "统计摘要" in preview.text and "业务写入 1 次" in preview.text
    assert uid not in preview.text and "观星" not in preview.text
    small = await client.get(path + "/summary?download=true")
    assert small.headers["content-disposition"] == 'attachment; filename="webpilot-summary.html"'
    assert small.content == preview.content
    download = await client.get(path + "/export")
    assert download.status_code == 200
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        assert len(archive.namelist()) == len(steps) + 2
        assert json.loads(archive.read("run.json")) == result
        lines = archive.read("trace.jsonl").splitlines()
        assert len(lines) == len(steps)
        assert archive.read(json.loads(lines[0])["frame"]) == frame.content
        assert b"testsecret" not in b"".join(lines)
    assert (await client.get("/api/runs", params={"status": "succeeded", "q": "观星"})).json() == [
        result
    ]
    assert (await client.get("/api/runs", params={"status": "failed"})).json() == []
    assert (await client.delete(path)).status_code == 204
    for tail in ["", "/frames/1", "/steps", "/events", "/export", "/summary"]:
        assert (await client.get(path + tail)).status_code == 404


@pytest.mark.browser
async def test_retried_delivery_resolves_the_same_run_at_capacity_and_after_cancellation(client):
    key = "8c457f17-08de-4781-99d0-dc48ff5ccd65"
    headers = {"Idempotency-Key": key}
    other = {"Idempotency-Key": "b" * 32}
    config = (await client.get("/api/config")).json()
    assert config["idempotent_submissions"] and config["submission_lookup"]
    assert (await client.get("/api/submissions", headers=headers)).json() == {"id": None}
    assert (await client.get("/api/submissions")).status_code == 422
    data = {"scenario": "lantern", "record": False, "pace_ms": 2000}
    for bad in ("wrong", "", "a" * 31, "g" * 32):
        response = await client.post("/api/runs", headers={"Idempotency-Key": bad}, json=data)
        assert response.status_code == 422
        result = await client.get("/api/submissions", headers={"Idempotency-Key": bad})
        assert result.status_code == 422
    duplicate = [("Idempotency-Key", key), ("Idempotency-Key", "b" * 32)]
    assert (await client.post("/api/runs", headers=duplicate, json=data)).status_code == 422
    assert (await client.get("/api/submissions", headers=duplicate)).status_code == 422
    assert (await client.get("/api/runs")).json() == []
    first, repeat = await asyncio.gather(
        client.post("/api/runs", headers=headers, json=data),
        client.post("/api/runs", headers=headers, json=data),
    )
    assert first.status_code == repeat.status_code == 202
    uid = first.json()["id"]
    assert repeat.json()["id"] == uid and key not in repeat.text
    match = await client.get("/api/submissions", headers={"Idempotency-Key": key.upper()})
    assert match.json() == {"id": uid} and match.headers["Cache-Control"] == "no-store"
    second = (await client.post("/api/runs", headers=other, json=data)).json()
    assert second["id"] != uid
    assert (await client.post("/api/runs", json=data)).status_code == 429
    assert (await client.post("/api/runs", headers=headers, json=data)).json()["id"] == uid
    conflict = await client.post("/api/runs", headers=headers, json=data | {"seed": 145})
    assert conflict.status_code == 409 and uid not in conflict.text
    assert len((await client.get("/api/runs")).json()) == 2
    await client.post(f"/api/runs/{second['id']}/cancel")
    stopped = await client.post(f"/api/runs/{uid}/cancel")
    replay = await client.post("/api/runs", headers=headers, json=data)
    assert stopped.json() == replay.json() and replay.json()["status"] == "cancelled"
    assert (await client.get("/api/health")).json()["busy"] == 0
    assert (await client.get("/api/submissions", headers=headers)).json() == {"id": uid}
    assert (await client.delete(f"/api/runs/{uid}")).status_code == 204
    assert (await client.get("/api/submissions", headers=headers)).json() == {"id": None}


async def test_queue_limit_cancellation_and_no_record(client):
    data = {"scenario": "lantern", "record": False, "pace_ms": 1500}
    first = (await client.post("/api/runs", json=data)).json()
    url = "/api/runs/" + first["id"]
    await until(client, url, lambda view: view["metrics"]["steps"] == 1)
    second = (await client.post("/api/runs", json=data)).json()
    second_url = "/api/runs/" + second["id"]
    assert (await client.get(second_url)).json()["run"]["status"] == "queued"
    assert (await client.post(second_url + "/pause")).status_code == 409
    assert (await client.post("/api/runs", json=data)).status_code == 429
    assert (await client.post(second_url + "/cancel")).json()["status"] == "cancelled"
    assert (await client.post(url + "/cancel")).json()["status"] == "cancelled"
    assert (await client.get(url + "/frames/1")).status_code == 404
    steps = (await client.get(url + "/steps")).json()
    assert steps[0]["frame"] is None
    with zipfile.ZipFile(io.BytesIO((await client.get(url + "/export")).content)) as archive:
        assert set(archive.namelist()) == {"run.json", "trace.jsonl"}
    assert (await client.get("/api/health")).json()["busy"] == 0


async def test_report_discovery_excludes_incomplete_invalid_and_symlinked_data(client, tmp_path):
    root = tmp_path / "results"
    exp = Experiment(suite="lab", policy="local", modes=["auto"], cases=["booking"])
    trial = Trial(
        seed=42,
        case="booking",
        mode="auto",
        trace=[],
        result=RunResult(
            id="unit",
            goal="task",
            status=Status.SUCCEEDED,
            check=Check(passed=True, detail="ok"),
            metrics=Metrics(),
        ),
    )
    report = Report(
        manifest=Manifest(experiment=exp, runtime={}, fingerprint="test"),
        finished_at=datetime.now(UTC),
        summaries=[summarize(Mode.AUTO, [trial])],
        trials=[trial],
    )
    report.write(root / "ready")
    (root / "incomplete").mkdir()
    (root / "invalid").mkdir()
    (root / "invalid" / "report.json").write_text("{}")
    (root / "alias").symlink_to(root / "ready", target_is_directory=True)
    reports = (await client.get("/api/reports")).json()
    assert len(reports) == 1 and reports[0]["id"] == "ready"
    assert (await client.get("/api/reports/invalid")).status_code == 409
    assert (await client.get("/api/reports/incomplete")).status_code == 404
    assert (await client.get("/api/reports/alias")).status_code == 404
    assert (await client.get("/api/reports/ready")).json() == report.model_dump(mode="json")
    for kind in ("json", "md", "csv", "html"):
        resp = await client.get("/api/reports/ready/download/" + kind)
        assert resp.status_code == 200 and "attachment" in resp.headers["content-disposition"]
    (root / "ready" / "runs.csv").unlink()
    (root / "ready" / "runs.csv").symlink_to(root / "ready" / "report.json")
    assert (await client.get("/api/reports/ready/download/csv")).status_code == 404


async def test_checkpoint_preview_counts_only_complete_rows_and_is_read_only(client, tmp_path):
    root = tmp_path / "results"
    folder = root / "working"
    folder.mkdir(parents=True)
    exp = Experiment(suite="lab", policy="model", modes=["dom", "auto"], cases=["blue"])
    manifest = Manifest(experiment=exp, runtime={"model": "private-model"}, fingerprint="code")
    file = folder / "manifest.json"
    file.write_text(manifest.model_dump_json())
    url = "/api/reports/progress/checkpoints"
    start = (await client.get(url)).json()
    assert start[0]["completed"] == 0 and start[0]["total"] == 2
    assert start[0]["last_case"] is None
    trial = Trial(
        seed=42,
        case="blue",
        mode="dom",
        trace=[],
        result=RunResult(
            id="test",
            goal="private-goal",
            status="failed",
            metrics=Metrics(),
            error_code="loop",
            reason="private-reason",
        ),
    )
    rows = folder / "trials.jsonl"
    raw = trial.model_dump_json().encode() + b'\n{"seed":42,'
    rows.write_bytes(raw)
    (root / "alias").symlink_to(folder, target_is_directory=True)
    linked = root / "linked"
    linked.mkdir()
    (linked / "manifest.json").write_text(manifest.model_dump_json())
    (linked / "trials.jsonl").symlink_to(rows)
    response = await client.get(url)
    assert response.status_code == 200 and "private-" not in response.text
    [progress] = response.json()
    assert progress["id"] == "working"
    assert progress["last_seed"] == 42 and progress["last_case"] == "blue"
    assert progress["last_mode"] == "dom"
    assert progress["completed"] == 1 and progress["pending_line"]
    assert rows.read_bytes() == raw and len(list(folder.iterdir())) == 2
    assert (await client.get("/api/reports")).json() == []
    rows.write_text(trial.model_copy(update={"mode": Mode.AUTO}).model_dump_json() + "\n")
    assert (await client.get(url)).json() == []
    rows.write_bytes(b"{broken}\n")
    assert (await client.get(url)).json() == []
    rows.write_text(trial.model_dump_json() + "\n")
    assert (await client.get(url)).json()[0]["pending_line"] is False
    (folder / "report.json").write_text("{}")
    assert (await client.get(url)).json() == []


async def test_gym_web_boundary_never_accepts_custom_goals_or_local_pages(client, monkeypatch):
    from webpilot import service
    from webpilot.eval.miniwob import TASKS

    monkeypatch.setenv("MINIWOB_URL", "https://example.invalid/")
    state = (await client.get("/api/gym")).json()
    assert not state["available"]
    assert state["tasks"] == list(TASKS)
    assert "testsecret" not in str(state) and "hidden.invalid" not in str(state)
    base = {"scenario": "miniwob-click-checkboxes"}
    assert (await client.post("/api/runs", json=base)).status_code == 422
    monkeypatch.setattr(service, "check_gym", lambda cases: None)
    monkeypatch.setattr(service, "fixture_digest", lambda root, cases: "different")
    assert not (await client.get("/api/gym")).json()["available"]
    assert (await client.post("/api/runs", json=base)).status_code == 422

    def catalog(root, cases):
        if cases == service.PANEL_TASKS:
            raise ValueError("custom folder with older files")
        assert cases == TASKS and "read-table-2" in cases
        return service.CATALOG_SHA256

    monkeypatch.setattr(service, "fixture_digest", catalog)
    subset = (await client.get("/api/gym")).json()
    assert subset["available"] and subset["tasks"] == list(TASKS)
    assert "区域导航" in subset["panel_notice"] and "custom folder" not in str(subset)
    for extra in [
        {"scenario": "miniwob-click-tab-2"},
        {"scenario": "miniwob-unsupported"},
        {"scenario": "miniwob-"},
        {"goal": "Click another control"},
        {"expect_answer": "reward=1"},
        {"expect_url": "miniwob://click-checkboxes"},
        {"expect_title": "some title"},
        {"expect_text": "an answer"},
        {"mode": "vision"},
        {"policy": "model"},
        {"start_url": "https://example.invalid", "policy": "model"},
    ]:
        assert (await client.post("/api/runs", json=base | extra)).status_code == 422
    assert (await client.get("/api/runs")).json() == []


async def test_gym_rechecks_panel_assets_when_a_queued_task_starts(client, monkeypatch):
    from unittest.mock import AsyncMock

    from webpilot import service

    snapshots = iter(
        [
            service.GymInfo(available=True, tasks=service.BENCH_TASKS),
            service.GymInfo(available=True, tasks=service.TASKS, panel_notice="新版资源已变化"),
        ]
    )
    run = AsyncMock()
    monkeypatch.setattr(service, "gym_info", lambda: next(snapshots))
    monkeypatch.setattr(service, "run_gym", run)
    job = await client.post("/api/runs", json={"scenario": "miniwob-click-tab-2"})
    assert job.status_code == 202
    path = "/api/runs/" + job.json()["id"]
    final = await until(client, path, lambda view: view["result"] is not None)
    assert final["result"]["error_code"] == "gym_unavailable"
    assert "新版资源已变化" in final["result"]["reason"]
    run.assert_not_awaited()


@pytest.mark.parametrize("failure", ["cancel", "timeout", "worker"])
async def test_gym_cleans_up_failed_or_cancelled_initialization(client, monkeypatch, failure):
    from webpilot import service
    from webpilot.eval.gym import GymEnv, WorkerFailure

    started, closed = asyncio.Event(), asyncio.Event()

    async def start(self):
        started.set()
        if failure == "worker":
            raise WorkerFailure("not a user-facing exception")
        if failure == "timeout":
            raise TimeoutError
        await asyncio.Future()

    async def close(self):
        closed.set()

    monkeypatch.setattr(service, "gym_info", lambda: service.GymInfo(available=True))
    monkeypatch.setattr(GymEnv, "start", start)
    monkeypatch.setattr(GymEnv, "close", close)
    job = await client.post("/api/runs", json={"scenario": "miniwob-click-test"})
    assert job.status_code == 202
    path = "/api/runs/" + job.json()["id"]
    await asyncio.wait_for(started.wait(), 3)
    if failure == "cancel":
        await client.post(path + "/cancel")
    final = await until(client, path, lambda view: view["result"] is not None)
    assert closed.is_set()
    assert final["result"]["engine"] == "browsergym"
    assert (
        final["result"]["error_code"]
        == {"cancel": "cancelled", "timeout": "timeout", "worker": "gym_worker"}[failure]
    )
    assert "not a user-facing" not in final["result"]["reason"]


async def test_goal_preview_has_no_seed_hidden_state_or_execution(client):
    response = await client.post("/api/lab/preview", json={"goal": "将两件青湖水壶加购，预算250元"})
    assert response.status_code == 200
    data = response.json()
    assert data["intent"]["total_limit"] == 250 and data["intent"]["quantity"] == 2
    assert data["operations"] == ["bag_add"] and "129" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert "clarification" not in data
    question = (
        await client.post("/api/lab/preview", json={"goal": "加购两件青湖水壶，250 元以内"})
    ).json()
    assert not question["operations"] and question["intent"] is None
    options = question["clarification"]["options"]
    assert [option["goal"] for option in options] == [
        "加购两件青湖水壶，合计250 元以内",
        "加购两件青湖水壶，单价250 元以内",
    ]
    for body in (
        {"goal": "  "},
        {"goal": "a" * 1201},
        {"goal": "加购一件青湖水壶", "seed": 3},
        {"goal": "加购一件青湖水壶", "start_url": "https://invalid.test"},
    ):
        assert (await client.post("/api/lab/preview", json=body)).status_code == 422
    foreign = await client.post(
        "/api/lab/preview", headers={"Origin": "https://other.test"}, json={"goal": "查单"}
    )
    assert foreign.status_code == 403
    assert (await client.get("/api/runs")).json() == []


async def pending_approval(client, path):
    view = await until(
        client, path, lambda v: v["status"] in ("paused", "failed", "succeeded", "timeout")
    )
    assert view["status"] == "paused"
    snapshot = (await client.get(path)).json()["pending"]
    assert snapshot["write"]["phase"] == "approval"
    return snapshot["write"], {"ticket": snapshot["write"]["ticket"], "index": snapshot["index"]}


@pytest.mark.browser
@pytest.mark.parametrize(
    ("scenario", "first", "second", "state"),
    [
        ("booking", "周六 19:00", "周日 19:00", "rejected"),
        ("coupon", "本次合计 438 元", "减免 60 元，应付 378 元", "confirmed"),
    ],
)
async def test_each_submission_requires_its_own_current_confirmation(
    client, scenario, first, second, state, tmp_path
):
    from webpilot.web.trace import read_trace

    assert (await client.get("/api/config")).json()["confirm_writes"]
    request = {"scenario": scenario, "confirm_writes": True}
    headers = {"Idempotency-Key": "b" * 32}
    run = (await client.post("/api/runs", json=request, headers=headers)).json()
    path = "/api/runs/" + run["id"]
    one, token = await pending_approval(client, path)
    assert first in one["summary"]
    listing = await client.get("/api/runs?awaiting_approval=true")
    assert [v["id"] for v in listing.json() if v["awaiting_approval"]] == [run["id"]]
    assert "ticket" not in listing.text and token["ticket"] not in listing.text
    assert not (await client.get("/api/runs?awaiting_approval=true&offset=1")).json()
    assert not (await client.get("/api/runs?awaiting_approval=true&needs_review=true")).json()
    assert not (await client.get("/api/runs?awaiting_approval=true&q=absent")).json()
    assert "ticket" not in str(run)
    assert (await client.post("/api/runs", json=request, headers=headers)).json()["id"] == run["id"]
    assert (
        await client.post("/api/runs", json={"scenario": scenario}, headers=headers)
    ).status_code == 409
    for cmd in ("resume", "step", "pause"):
        assert (await client.post(path + "/" + cmd)).status_code == 409
    assert (
        await client.post(path + "/approve", json={**token, "index": token["index"] + 1})
    ).status_code == 409
    assert (
        await client.post(path + "/approve", json={**token, "ticket": "c" * 32})
    ).status_code == 409
    assert (await client.post(path + "/approve", json={"index": token["index"]})).status_code == 422
    assert (
        await client.post(path + "/approve", json=token, headers={"Origin": "https://else.invalid"})
    ).status_code == 403
    assert (await pending_approval(client, path)) == (one, token)
    # Two tabs may respond to the same prompt. Exactly one gets the grant.
    replies = await asyncio.gather(*[client.post(path + "/approve", json=token) for _ in range(2)])
    assert sorted(r.status_code for r in replies) == [200, 409]
    two, new = await pending_approval(client, path)
    assert second in two["summary"] and new["ticket"] != token["ticket"]
    assert new["index"] > token["index"]
    assert (await client.post(path + "/approve", json=token)).status_code == 409
    assert (
        await client.post(path + "/approve", json={**new, "ticket": token["ticket"]})
    ).status_code == 409
    assert (await pending_approval(client, path)) == (two, new)
    assert (await client.post(path + "/approve", json=new)).status_code == 200
    await until(client, path, lambda v: v["status"] == "succeeded")
    assert (await client.post(path + "/approve", json=new)).status_code == 409
    assert not (await client.get("/api/runs?awaiting_approval=true")).json()
    raw = (await client.get(path + "/export")).content
    archive = tmp_path / "approved.zip"
    archive.write_bytes(raw)
    with zipfile.ZipFile(archive) as bundle:
        saved = bundle.read("run.json") + bundle.read("trace.jsonl")
    assert all(t["ticket"].encode() not in saved for t in (token, new))
    view, steps = read_trace(archive)
    assert view.request.confirm_writes
    effects = [s.outcome.effect for s in steps if s.outcome.effect]
    assert [(e.status, e.approval) for e in effects] == [
        (state, one["summary"]),
        ("confirmed", two["summary"]),
    ]
    from webpilot.web.replay import zip_trace

    effects[-1].approval = ""
    archive.write_bytes(zip_trace(view, steps))
    with pytest.raises(ValueError, match="提交确认"):
        read_trace(archive)


@pytest.mark.browser
async def test_declining_a_confirmation_cannot_be_replayed_for_a_different_run(client):
    request = {"scenario": "lantern", "confirm_writes": True, "record": False}

    async def start():
        reply = (await client.post("/api/runs", json=request)).json()
        return "/api/runs/" + reply["id"]

    first = await start()
    proposal, token = await pending_approval(client, first)
    assert "晨光露营灯" in proposal["summary"]
    cancelled = (await client.post(first + "/cancel")).json()
    assert cancelled["status"] == "cancelled" and not cancelled["result"].get("write_review")
    assert not any(s["outcome"].get("effect") for s in (await client.get(first + "/steps")).json())
    assert (await client.post(first + "/approve", json=token)).status_code == 409
    again = await start()
    _, other = await pending_approval(client, again)
    assert other["index"] == token["index"] and other["ticket"] != token["ticket"]
    assert (await client.post(again + "/approve", json=token)).status_code == 409
    assert (await client.post(again + "/cancel")).status_code == 200


@pytest.mark.browser
@pytest.mark.parametrize(
    "goal", ["试算两件青湖水壶，合计不超过250元", "请加购两件青湖水壶，共250元以内"]
)
async def test_confirmation_cannot_override_a_read_only_request_or_budget(client, goal):
    reply = await client.post("/api/runs", json={"goal": goal, "confirm_writes": True})
    path = "/api/runs/" + reply.json()["id"]
    result = await until(client, path, lambda v: v["status"] not in ("queued", "running"))
    assert result["status"] == ("succeeded" if "试算" in goal else "failed")
    assert not result["result"]["check"]["assessment"]["commits"]
    assert not (await client.get(path)).json()["pending"]


async def test_confirmation_is_not_an_open_site_or_benchmark_option(client):
    for fields in (
        {"start_url": "https://example.com", "goal": "test", "policy": "model"},
        {"scenario": "miniwob-click-link"},
    ):
        r = await client.post("/api/runs", json={**fields, "confirm_writes": True})
        assert r.status_code == 422
