"""End-to-end UI test with a real loopback HTTP/SSE server and two Chromium instances."""

import asyncio
import json
import socket
import zipfile
from pathlib import Path

import pytest
import pytest_asyncio
import uvicorn
from playwright.async_api import Locator, expect
from playwright.async_api import TimeoutError as PlaywrightTimeout

from webpilot.config import Settings
from webpilot.eval.benchmark import benchmark
from webpilot.eval.report import Experiment
from webpilot.lab.scenarios import SCENARIOS
from webpilot.models import RunRequest, Status
from webpilot.service import Approval
from webpilot.storage import Conflict
from webpilot.web.api import create_app

pytestmark = pytest.mark.browser
ROOT = Path(__file__).resolve().parents[2]


@pytest_asyncio.fixture
async def workbench(tmp_path, request):
    settings = Settings(data_dir=tmp_path / "state", enable_web_model=False)
    reports = getattr(request, "param", tmp_path / "reports")
    app = create_app(settings, report_dir=reports)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            proxy_headers=False,
            log_level="error",
            ws="none",
            access_log=False,
        )
        service = uvicorn.Server(config)
        task = asyncio.create_task(service.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not service.started:
                    if task.done():
                        await task
                        raise RuntimeError("Web server did not start")
                    await asyncio.sleep(0.03)
            yield f"http://127.0.0.1:{port}", app.state.manager
        finally:
            service.should_exit = True
            # Playwright may spend 30 seconds reaping Chromium on a busy host.
            # Let cleanup finish instead of cancelling the ASGI lifespan mid-close.
            async with asyncio.timeout(45):
                await task


@pytest_asyncio.fixture
async def page(ui_browser, workbench):
    root, _ = workbench
    context = await ui_browser.new_context(viewport={"width": 1366, "height": 768})
    page = await context.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "response",
        lambda response: (
            errors.append(str(response.status) + " " + response.url)
            if response.status >= 500
            else None
        ),
    )
    page.set_default_timeout(10000)
    await page.goto(root + "/")
    await expect(page.locator("#launch")).to_be_enabled()
    try:
        yield page
    finally:
        await context.close()
    assert not errors


@pytest.mark.parametrize(
    "workbench", [Path(__file__).resolve().parents[2] / "reports"], indirect=True
)
async def test_bundled_reliability_link_and_return(page, workbench):
    root, _ = workbench
    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    await page.goto(root + "/#reports")
    link = page.get_by_role("link", name="可靠性实验")
    await expect(link).to_be_visible()
    for width in (320, 390, 1366):
        await page.set_viewport_size({"width": width, "height": 920})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    async with page.expect_response(root + "/reliability") as opening:
        await link.click()
    response = await opening.value
    policy = response.headers["content-security-policy"]
    assert "script-src 'sha256-" in policy and "frame-ancestors 'none'" in policy
    await expect(page.locator(".control .meta").first).to_contain_text("实际写入 3 次")
    for key in (
        "pages",
        "answers",
        "memory",
        "cost",
        "limits",
        "instructions",
        "decisions",
        "writes",
    ):
        await page.locator(f'nav a[href="#{key}"]').click()
        await expect(page.locator(f'nav a[href="#{key}"]')).to_have_attribute(
            "aria-current", "page"
        )
        assert await page.locator('a[href^=".."], a[href$=".md"]').count() == 0
    await page.get_by_role("link", name="评测报告").click()
    await expect(page.locator("#report")).to_be_visible()
    assert not errors


@pytest.mark.parametrize(
    "workbench", [Path(__file__).resolve().parents[2] / "reports"], indirect=True
)
async def test_import_example_as_a_local_preview_only(page, workbench):
    root, manager = workbench
    posts = []
    page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
    await page.set_viewport_size({"width": 320, "height": 890})
    await page.goto(root + "/reliability#instructions?case=sum&seed=5359")
    await page.locator(".limited [data-example-seed]").click()
    await expect(page.locator(".goal-summary")).to_contain_text("合计上限")
    await expect(page.locator(".goal-summary")).to_contain_text("250 元")
    assert page.url == root + "/#studio"
    assert await page.evaluate("sessionStorage.getItem('webpilot.example')") is None
    await page.locator("#review-dismiss").click()
    await expect(page.locator("#goal")).to_have_value("加购两件青湖水壶，共250元以内")
    await expect(page.locator('[data-policy="local"]')).to_have_attribute("aria-pressed", "true")
    await page.locator("#settings").click()
    await expect(page.locator('input[name="seed"]')).to_have_value("5359")
    assert posts == [root + "/api/lab/preview"] and not manager.jobs


@pytest.mark.parametrize(
    "workbench", [Path(__file__).resolve().parents[2] / "reports"], indirect=True
)
async def test_importing_price_question_never_launches_a_cart_operation(page, workbench):
    root, manager = workbench
    posts = []
    page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
    await page.goto(root + "/reliability#instructions?group=intent&case=cart_price&seed=5783")
    await page.locator(".limited [data-example-seed]").click()
    await expect(page.locator(".goal-summary")).to_contain_text("只读")
    await page.locator("#review-dismiss").click()
    await expect(page.locator("#goal")).to_have_value("加购两件青湖水壶的价格")
    assert posts == [root + "/api/lab/preview"] and not manager.jobs


async def test_pause_event_cannot_offer_a_step_while_the_pause_reply_is_pending(page, workbench):
    """The live event can replace the command buttons before the POST response arrives."""
    root, manager = workbench
    release = asyncio.Event()

    async def delay_reply(route):
        reply = await route.fetch()
        await release.wait()
        await route.fulfill(response=reply)

    view = manager.submit(RunRequest(scenario="booking", pace_ms=500))
    path = f"{root}/api/runs/{view.id}"
    await page.route(path + "/pause", delay_reply)
    await page.goto(root + "/#run/" + view.id)
    step = page.locator("[data-command=step]")
    try:
        await page.locator("[data-command=pause]").click()
        await expect(page.locator("#status")).to_contain_text("已暂停")
        assert await step.is_disabled()
        assert await page.locator("[data-command=resume]").is_disabled()
    finally:
        release.set()
    await expect(step).to_be_enabled()
    before = manager.journal.get(view.id).metrics.steps
    async with page.expect_response(path + "/step"):
        await step.click()
    await expect(page.locator("#step-count")).to_contain_text(f"{before + 1} 步")
    await expect(page.locator("#status")).to_contain_text("已暂停")
    assert manager.journal.get(view.id).metrics.steps == before + 1
    await manager.control(view.id, "cancel")


async def test_sample_selection_pause_step_resume_replay_export_and_delete(
    page, workbench, tmp_path
):
    _, manager = workbench
    launch = page.locator("#launch")
    assert await launch.evaluate("el => el.getBoundingClientRect().bottom <= innerHeight")
    await page.locator("#all-examples").click()
    await expect(page.locator(".example-row")).to_have_count(8)
    await page.locator("[data-key=booking]").click()
    await expect(page.locator("#goal")).to_have_value(SCENARIOS["booking"].goal)
    await expect(page.locator("#url")).to_contain_text("/events/stars")
    await page.locator("#settings").click()
    await page.locator("input[name=pace_ms]").fill("500")
    await page.locator("#preferences [type=submit]").click()
    await launch.click()
    await expect(page.locator("#status")).to_contain_text("执行中")
    await page.locator("[data-command=pause]").click()
    await expect(page.locator("#status")).to_contain_text("已暂停")
    uid = page.url.rsplit("/", 1)[-1]
    initial = manager.journal.get(uid).metrics.steps
    await page.locator("[data-command=step]").click()
    await expect(page.locator("#step-count")).to_contain_text(f"{initial + 1} 步", timeout=15000)
    await expect(page.locator("#status")).to_contain_text("已暂停")
    assert manager.journal.get(uid).metrics.steps == initial + 1
    await page.locator("[data-command=resume]").click()
    await expect(page.locator("#trace [data-index='3']")).to_be_visible(timeout=15000)
    await page.locator("#trace [data-index='1']").click()
    await expect(page.locator("#follow")).to_be_visible()
    await expect(page.locator("#trace [data-index='4']")).to_be_visible(timeout=15000)
    await expect(page.locator("#counter")).to_contain_text("1 /")
    await page.locator("#follow").click()
    await expect(page.locator("#status")).to_contain_text("验证通过", timeout=30000)
    assert len(manager.journal.steps(uid)) == 8
    await expect(page.locator(".verdicts .yes")).to_have_count(4)
    await expect(page.locator(".event-log summary")).to_contain_text("1 次写入")
    await page.locator(".event-log summary").click()
    await expect(page.locator(".event-log li")).to_have_text(["首选场次满员", "记录预约"])
    await page.locator("#trace [data-index='6']").click()
    await expect(page.locator("#viewport .target")).to_have_count(1)
    await expect(page.locator("#inspect")).to_contain_text("周日")
    await page.locator("#expand").click()
    await expect(page.locator("dialog[open] .viewport img")).to_be_visible()
    await page.keyboard.press("Escape")
    await page.keyboard.press("ArrowLeft")
    await expect(page.locator("#counter")).to_have_text("5 / 8")
    await expect(page.locator("#inspect")).to_contain_text("满员")
    await expect(page.locator(".write-receipt")).to_contain_text("预约 · 页面拒绝")
    await page.locator("[data-pane=elements]").click()
    next_id = await page.locator('.element:enabled[aria-pressed="false"]').first.get_attribute(
        "data-element"
    )
    candidate = page.locator(f'[data-element="{next_id}"]')
    await candidate.click()
    await expect(candidate).to_have_attribute("aria-pressed", "true")
    await expect(candidate).to_be_focused()
    await expect(page.locator("#viewport .target b")).to_have_text(f"#{next_id}")
    assert await page.locator("#inspect").get_attribute("aria-pressed") is None
    await page.locator("[data-pane=ax]").click()
    await expect(page.locator("#inspect")).to_contain_text("预约")
    await page.locator("[data-pane=cost]").click()
    await expect(page.locator("#inspect")).to_contain_text("重规划 1 次")
    await page.locator("[data-pane=context]").click()
    await expect(page.locator("#inspect .raw")).to_contain_text("第 5 步")
    await expect(page.locator("#inspect")).to_contain_text("未调用模型")
    async with page.expect_download() as dl:
        await page.locator("#export").click()
    download = await dl.value
    with zipfile.ZipFile(await download.path()) as archive:
        assert json.loads(archive.read("run.json"))["id"] == uid
        assert len(archive.read("trace.jsonl").splitlines()) == 8
    async with page.expect_download() as offline:
        await page.locator("#offline").click()
    recording = await offline.value
    destination = tmp_path / "replay.html"
    await recording.save_as(destination)
    recorded = await page.context.new_page()
    requests = []
    recorded.on("request", lambda req: requests.append(req.url.split(":")[0]))
    await recorded.goto(destination.as_uri())
    await expect(recorded.locator("#counter")).to_have_text("1 / 8")
    await expect(recorded.locator(".verdicts .yes")).to_have_count(4)
    await recorded.locator("[data-index='7']").click()
    card = recorded.locator(".write-receipt")
    await expect(card).to_contain_text("提交内容与回执一致")
    assert (await card.inner_text()).count("周日") == 1
    await recorded.locator("[data-index='5']").click()
    await expect(recorded.locator("#inspect")).to_contain_text("满员")
    await expect(recorded.locator("#viewport img")).to_be_visible()
    await recorded.locator("[data-index='8']").click()
    await recorded.locator("[data-pane=context]").click()
    await expect(recorded.locator("#inspect .raw")).to_contain_text("较早的 2 步已压缩")
    assert await recorded.locator("#inspect .raw").text_content() == (
        manager.journal.steps(uid)[-1].context.text
    )
    assert not {"http", "https"}.intersection(requests)
    await recorded.close()
    await page.locator("[data-tab=history]").click()
    await expect(page.locator(".task-name")).to_have_count(1)
    await page.locator("#search").fill("没有这样的任务")
    await expect(page.locator("#rows")).to_contain_text("没有匹配")
    await page.locator("#search").fill(uid[:8])
    await page.locator("[data-delete]").click()
    await page.locator("#remove").click()
    await expect(page.locator("#rows")).to_contain_text("没有匹配")
    assert not manager.journal.recent()


async def test_responsive_layout_disabled_model_and_untrusted_text(page, workbench):
    _, manager = workbench
    test_string = "<b>plain label</b>"
    entry = manager.journal.create(RunRequest(goal=test_string))
    manager.journal.abort(entry.id)
    for width, height in [(1280, 720), (768, 980), (390, 844), (320, 680)]:
        await page.set_viewport_size({"width": width, "height": height})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator("[data-policy=model]").click()
    await expect(page.locator("#launch")).to_be_disabled()
    await expect(page.locator("#policy-info")).to_contain_text("未启用")
    await page.locator("[data-policy=local]").click()
    await expect(page.locator("#launch")).to_be_enabled()
    await page.locator("[data-tab=history]").click()
    await expect(page.locator(".task-name a")).to_have_text(test_string)
    assert await page.locator(".task-name b").count() == 0
    await page.locator(".task-name a").click()
    await expect(page.locator("#current-goal")).to_have_text(test_string)
    assert await page.locator("#current-goal b").count() == 0


@pytest.mark.parametrize("lost", [1, 2])
async def test_lost_launch_ack_reuses_one_run_but_deliberate_rerun_uses_a_new_key(
    page, workbench, lost
):
    _, manager = workbench
    accepted = []

    async def lose_response(route):
        # Send the real POST to the server first, then discard its reply.
        reply = await route.fetch()
        view = await reply.json()
        accepted.append((route.request.headers.get("idempotency-key"), view["id"]))
        if len(accepted) == 1:
            await route.abort()
        elif len(accepted) <= lost:
            await route.fulfill(status=202, content_type="application/json", body='{"id":')
        else:
            await route.fulfill(response=reply)

    await page.route("**/api/runs", lose_response)
    await page.locator("#launch").click()
    if lost == 2:
        await expect(page.locator(".toast")).to_contain_text("未确认是否已创建任务")
        await page.locator("#launch").click()
    await expect(page.locator("#run-title")).to_be_visible()
    assert len(accepted) == lost + 1 and len(set(accepted)) == 1
    key, uid = accepted[0]
    assert key and page.url.endswith("#run/" + uid)
    assert len(manager.journal.recent()) == 1
    if not manager.journal.get(uid).status.terminal:
        await manager.control(uid, "cancel")
    await page.locator("#again").click()
    await expect(page).not_to_have_url(page.url.split("#")[0] + "#run/" + uid)
    assert len(accepted) == lost + 2 and accepted[-1][0] != key and accepted[-1][1] != uid
    assert len(manager.journal.recent()) == 2


async def test_reloading_an_unacknowledged_launch_only_reads_the_original_id(page, workbench):
    _, manager = workbench
    calls = []

    async def drop(route):
        response = await route.fetch()
        body = await response.json()
        calls.append((route.request.headers["idempotency-key"], body["id"]))
        await route.abort()

    await page.route("**/api/runs", drop)
    await page.locator("#launch").click()
    recover = page.locator("#recover-launch")
    await expect(recover).to_contain_text("找到了上次启动的任务")
    key, uid = calls[0]
    assert calls == [(key, uid)] * 2
    assert await page.evaluate("sessionStorage.getItem('webpilot.unacknowledged')") == key
    await page.set_viewport_size({"width": 320, "height": 720})
    await page.reload()
    await expect(recover).to_contain_text("找到了上次启动的任务")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator("#launch").click()
    await expect(page.locator(".toast")).to_contain_text("上一次启动还未确认")
    await recover.get_by_role("link", name="打开原任务").click()
    await expect(page.locator("#run-title")).to_be_visible()
    assert page.url.endswith("#run/" + uid)
    assert len(calls) == 2 and len(manager.journal.recent()) == 1
    assert await page.evaluate("sessionStorage.getItem('webpilot.unacknowledged')") is None
    await expect(recover).to_have_count(0)


async def test_lookup_failure_can_be_retried_or_dismissed_without_creating_a_run(page, workbench):
    _, manager = workbench
    await page.evaluate("sessionStorage.setItem('webpilot.unacknowledged',crypto.randomUUID())")
    await page.route("**/api/submissions", lambda route: route.abort(), times=1)
    await page.reload()
    recover = page.locator("#recover-launch")
    await expect(recover).to_contain_text("恢复连接")
    await recover.get_by_role("button", name="重新查找").click()
    await expect(recover).to_contain_text("暂未查到")
    await recover.get_by_role("button", name="忽略提示").click()
    await page.reload()
    await expect(page.locator("#launch")).to_be_enabled()
    await expect(recover).to_have_count(0)
    assert not manager.journal.recent()


async def test_explicit_queue_rejection_is_not_retried_automatically(page, workbench):
    _, manager = workbench
    calls = []

    async def busy(route):
        calls.append(route.request.headers.get("idempotency-key"))
        await route.fulfill(status=429, json={"detail": "队列忙，请稍后重试"})

    await page.route("**/api/runs", busy)
    await page.locator("#launch").click()
    await expect(page.locator(".toast")).to_contain_text("队列忙")
    await expect(page.locator("#launch")).to_be_enabled()
    assert len(calls) == 1 and calls[0]
    assert not manager.journal.recent()


@pytest.mark.parametrize("first", [408, 502])
async def test_error_page_after_acceptance_retries_only_the_original_key(
    ui_browser, workbench, first
):
    # These two HTTP errors are intentional. Keep the default page fixture's
    # unexpected-5xx assertions in force for all ordinary workbench tests.
    root, manager = workbench
    context = await ui_browser.new_context()
    page = await context.new_page()
    accepted = []

    async def error_page(route):
        reply = await route.fetch()
        view = await reply.json()
        accepted.append((route.request.headers.get("idempotency-key"), view["id"]))
        if len(accepted) == 1:
            await route.fulfill(status=first, content_type="text/html", body="<p>Timeout</p>")
        else:
            await route.fulfill(response=reply)

    try:
        await page.route("**/api/runs", error_page)
        await page.goto(root + "/")
        await page.locator("#launch").click()
        await expect(page.locator("#run-title")).to_be_visible()
        assert len(accepted) == 2 and accepted[0][0] and accepted[0] == accepted[1]
        assert len(manager.journal.recent()) == 1
        assert page.url.endswith("#run/" + accepted[0][1])
        assert await page.evaluate("sessionStorage.getItem('webpilot.unacknowledged')") is None
    finally:
        await context.close()


async def test_rejected_retry_does_not_erase_the_unresolved_launch_on_draft_change(page, workbench):
    _, manager = workbench
    keys = []

    async def drop_then_reject(route):
        keys.append(route.request.headers["idempotency-key"])
        if len(keys) == 1:
            await route.fetch()
            await route.abort()
        elif len(keys) == 2:
            await route.fulfill(status=429, json={"detail": "稍后再试"})
        else:
            await route.continue_()

    await page.route("**/api/runs", drop_then_reject)
    await page.locator("#launch").click()
    recover = page.locator("#recover-launch")
    await expect(recover).to_contain_text("找到了上次启动的任务")
    assert len(keys) == 2 and keys[0] == keys[1]
    await page.locator("#goal").fill("加购两件青湖水壶，共 258 元以内")
    await page.locator("#launch").click()
    await expect(page.locator(".toast", has_text="上一次启动还未确认")).to_be_visible()
    assert await page.evaluate("sessionStorage.getItem('webpilot.unacknowledged')") == keys[0]
    assert len(keys) == 2 and len(manager.journal.recent()) == 1
    await recover.get_by_role("button", name="忽略提示").click()
    await page.locator("#launch").click()
    await expect(page.locator("#run-title")).to_be_visible()
    assert len(keys) == 3 and keys[-1] != keys[0] and len(manager.journal.recent()) == 2


async def test_review_filter_and_replay_separate_missing_and_recorded_steps(
    page, workbench, tmp_path, monkeypatch
):
    root, manager = workbench
    db = manager.journal
    interrupted = db.create(RunRequest(goal="模拟预约两人"))
    db.transition(interrupted.id, Status.RUNNING)
    db.begin_write(interrupted.id, "reserve")
    db.abort(interrupted.id, "restart", "进程已退出")
    db.abort(db.create(RunRequest(goal="其他取消记录")).id)
    reached = asyncio.Event()
    original = Locator.click

    async def hang_after_add(locator, **options):
        submitting = not options.get("trial") and await locator.get_attribute("id") == "add"
        await original(locator, **options)
        if submitting:
            reached.set()
            await asyncio.Future()

    with monkeypatch.context() as patch:
        patch.setattr(Locator, "click", hang_after_add)
        entry = manager.submit(RunRequest(scenario="lantern"))
        await asyncio.wait_for(reached.wait(), timeout=20)
        stopped = await manager.control(entry.id, "cancel")
    step = stopped.metrics.steps
    assert step > 1 and stopped.result.write_review.recorded
    await page.goto(root + "/#history")
    await expect(page.locator(".task-name")).to_have_count(3)
    await page.locator("#filter").select_option("review")
    await expect(page.locator(".task-name")).to_have_count(2)
    await expect(page.locator(".review-link")).to_have_count(2)
    await page.set_viewport_size({"width": 390, "height": 900})
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator("#search").fill("预约")
    await expect(page.locator(".review-link")).to_have_count(1)
    await page.locator(".review-link").click()
    await expect(page.locator("#outcome")).to_contain_text("第 1 步预约可能已生效")
    await expect(page.locator("#review-step")).to_have_count(0)
    await expect(page.locator(".trace-step")).to_have_count(0)
    await expect(page.locator("#again")).to_contain_text("新会话重跑")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    saved = tmp_path / "review.html"
    response = await page.request.get(root + f"/api/runs/{entry.id}/replay")
    assert response.ok
    saved.write_bytes(await response.body())
    for target in (root + "/#run/" + entry.id, saved.as_uri()):
        await page.goto(target)
        await expect(page.locator("#outcome")).to_contain_text("提交待核对")
        await page.locator('[data-index="1"].trace-step').click()
        await page.locator("[data-pane=context]").click()
        await page.locator("#review-step").click()
        await expect(page.locator('.trace-step[aria-pressed="true"]')).to_have_attribute(
            "data-index", str(step)
        )
        await expect(page.locator(".write-receipt")).to_contain_text("未核实")
        await expect(page.locator(".write-receipt")).to_be_focused()
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert len(db.recent()) == 3


async def test_completed_benchmark_download_and_drilldown(page, workbench, tmp_path):
    _, manager = workbench
    plan = Experiment(
        suite="lab", policy="local", modes=["dom", "auto"], cases=["color"], seeds=[42]
    )
    directory = tmp_path / "reports" / "example"
    report = await benchmark(plan, directory, manager.settings)
    assert [summary.passed for summary in report.summaries] == [0, 1]
    resumed = await benchmark(plan, directory, manager.settings, resume=True)
    assert resumed.trials == report.trials
    partial = tmp_path / "reports" / "partial"
    partial.mkdir()
    (partial / "manifest.json").write_text(report.manifest.model_dump_json())
    (partial / "trials.jsonl").write_text(report.trials[0].model_dump_json() + "\n")
    await page.locator("[data-tab=reports]").click()
    await expect(page.locator("#checkpoint-list")).to_contain_text("partial")
    await expect(page.locator("#checkpoint-list")).to_contain_text("1 / 2")
    await expect(page.locator("#report option")).to_have_count(1)
    await expect(page.locator("#graph")).to_contain_text("100%")
    await page.locator("#metric").select_option("mean_steps")
    await expect(page.locator("#graph")).not_to_contain_text("%")
    await page.locator("#paired summary").click()
    await expect(page.locator("#pair-summary")).to_contain_text("新增通过 1 对")
    await page.locator("[data-pair-index]").click()
    await expect(page.locator(".side-by-side .trial")).to_have_count(2)
    await expect(page.locator("#trial-details h3").first).to_contain_text("仅 DOM")
    await expect(page.locator("#trial-details h3").last).to_contain_text("智能切换")
    fragment = "#reports/example/pair/example.dom/example.auto/color/42"
    await expect(page).to_have_url(workbench[0] + "/" + fragment)
    await page.reload()
    await expect(page.locator(".side-by-side .trial")).to_have_count(2)
    await page.keyboard.press("Escape")
    await expect(page).to_have_url(workbench[0] + "/#reports/example")
    await page.locator("#open-pair").click()
    await expect(page.locator("#trial-details")).to_contain_text("橙色")
    await page.keyboard.press("Escape")
    await page.locator("#diagnostics summary").click()
    await expect(page.locator("#diag-mode")).to_have_value("auto")
    await expect(page.locator("#diag-aggregate")).to_contain_text("平均耗时")
    await expect(page.locator("#diag-list")).to_contain_text("直接通过")
    await page.locator("#diag-type").select_option("confirmed")
    await expect(page.locator(".diag-row")).to_have_count(1)
    await page.locator(".diag-row").click()
    await expect(page.locator("#trial-details .verdicts .yes")).to_have_count(4)
    await expect(page.locator("#trial-details .write-receipt")).to_contain_text(
        "加入购物袋 · 已确认"
    )
    await page.keyboard.press("Escape")
    await page.locator("#diag-mode").select_option("dom")
    await page.locator("#diag-type").select_option("failed")
    await page.locator("#diag-order").select_option("steps")
    await expect(page.locator(".diag-row")).to_have_count(1)
    await page.locator(".diag-row").click()
    await expect(page.locator(".short-trace details[open]")).to_contain_text("stopped")
    await page.keyboard.press("Escape")
    await page.locator(".cell.green").click()
    await expect(page.locator("#trial-details")).to_contain_text("橙色")
    await page.locator(".short-trace details").first.locator("summary").click()
    await expect(page.locator(".short-trace details[open]")).to_contain_text("感知")
    await page.keyboard.press("Escape")
    async with page.expect_download() as dl:
        await page.locator('a[href$="download/json"]').click()
    download = await dl.value
    assert (
        json.loads((await download.path()).read_text())["trials"]
        == report.model_dump(mode="json")["trials"]
    )
    async with page.expect_download() as standalone:
        await page.locator('a[href$="download/html"]').click()
    file = tmp_path / "offline-report.html"
    await (await standalone.value).save_as(file)
    offline = await page.context.new_page()
    requests = []
    offline.on("request", lambda req: requests.append(req.url.split(":")[0]))
    await offline.goto(file.as_uri())
    await expect(offline.locator("#graph")).to_contain_text("100%")
    await offline.locator("#diagnostics summary").click()
    await expect(offline.locator(".latency-parts")).to_contain_text("执行与核验")
    await expect(offline.locator("#diag-list")).to_contain_text("直接通过")
    await offline.locator(".cell.green").click()
    await expect(offline.locator("#trial-details")).to_contain_text("橙色")
    await expect(offline).to_have_url(file.as_uri() + "#reports/example/trial/auto/color/42")
    await offline.reload()
    await expect(offline.locator("#modal-title")).to_contain_text("智能切换")
    await offline.keyboard.press("Escape")
    await offline.goto(file.as_uri() + fragment)
    await expect(offline.locator("#trial-details")).to_contain_text("橙色")
    await offline.keyboard.press("Escape")
    await offline.goto(file.as_uri() + "#reports/example/pair/example.dom/absent.auto/color/42")
    await expect(offline.locator("#report-warning")).to_be_visible()
    await expect(offline.locator("#modal")).to_be_hidden()
    async with offline.expect_download() as local:
        await offline.locator("a[download$='.csv']").click()
    assert (await (await local.value).path()).read_bytes() == (directory / "runs.csv").read_bytes()
    assert not {"https", "http"}.intersection(requests)
    await expect(offline.locator(".checkpoints")).to_have_count(0)
    await offline.close()
    report.write(partial)
    await page.locator("#refresh-checkpoints").click()
    await expect(page.locator(".checkpoint-finished")).to_contain_text("已生成完整报告")
    await page.locator(".checkpoint-finished a").click()
    await expect(page.locator("#report")).to_have_value("partial")
    await expect(page.locator("#report option")).to_have_count(2)
    await expect(page.locator(".checkpoints")).to_be_hidden()


@pytest.mark.gym
async def test_gym_workbench_uses_environment_goal_reward_and_full_viewport(page, workbench):
    import os

    from webpilot.service import gym_info

    if not gym_info().available and os.getenv("WEBPILOT_REQUIRE_GYM") != "1":
        pytest.skip("requires local BrowserGym fixtures")
    _, manager = workbench
    await page.locator("#goal").fill("保留在商城的草稿")
    await page.locator(".env-switch [href='#gym']").click()
    await expect(page.locator("#gym-task option")).to_have_count(len(gym_info().tasks))
    await expect(page.locator("#goal")).to_have_count(0)
    await expect(page.locator("#launch")).to_be_enabled()
    await expect(page.locator(".gym-caption")).to_contain_text("Select")
    await page.locator("#gym-task").select_option("miniwob-read-table")
    await expect(page.locator(".gym-caption")).to_contain_text("value of Gender")
    await expect(page.locator("#gym-purpose")).to_contain_text("找出")
    await page.locator("#gym-task").select_option("miniwob-read-table-2")
    await expect(page.locator(".gym-caption")).to_contain_text("each label")
    await expect(page.locator("#gym-purpose")).to_contain_text("回读")
    await page.locator("#gym-task").select_option("miniwob-enter-text")
    await expect(page.locator("#gym-purpose")).to_contain_text("正奖励")
    await expect(page.locator("#url")).to_have_text("miniwob://enter-text")
    await expect(page.locator(".gym-caption")).to_contain_text("Ashlea")
    await page.locator("#gym-seed").click()
    await expect(page.locator("#criteria")).to_be_hidden()
    await page.locator("input[name=seed]").fill("27")
    await page.locator("#preferences button[type=submit]").click()
    await expect(page.locator("#gym-seed")).to_contain_text("27")
    await expect(page.locator(".gym-caption")).to_contain_text("种子 42")
    await page.locator("#launch").click()
    await expect(page.locator("#status")).to_contain_text("验证通过", timeout=40000)
    uid = page.url.rsplit("/", 1)[1]
    view, steps = manager.journal.archive(uid)
    assert view.result.engine == "browsergym" and view.result.id == uid
    assert view.request.goal == view.result.goal and "Ashlea" not in view.request.goal
    assert view.result.check.evidence == ["browsergym/miniwob.enter-text", "seed=27", "reward=1"]
    assert len(steps) == 2 and steps[0].observation.preview
    await expect(page.locator("#current-goal")).to_have_text(view.request.goal)
    await expect(page.locator(".gym-caption")).to_contain_text(view.request.goal)
    await expect(page.locator("#outcome")).to_contain_text("奖励 1")
    await expect(page.locator("#viewport .gym-source .target")).to_be_visible()
    await page.locator("#expand").click()
    await expect(page.locator("dialog .viewport img")).to_be_visible()
    await expect(page.locator("dialog .gym-crop")).to_have_count(0)
    await page.keyboard.press("Escape")
    await page.locator("#edit").click()
    await expect(page.locator("#gym-task")).to_have_value("miniwob-enter-text")
    await expect(page.locator("#gym-seed")).to_contain_text("27")
    await page.locator(".env-switch [href='#studio']").click()
    await expect(page.locator("#goal")).to_have_value("保留在商城的草稿")


@pytest.mark.gym
async def test_panel_workbench_shows_real_pre_click_links_and_restores_the_record(page, workbench):
    import os

    from webpilot.eval.miniwob import BENCH_TASKS, PANEL_TASKS
    from webpilot.service import gym_info

    if gym_info().tasks != BENCH_TASKS and os.getenv("WEBPILOT_REQUIRE_GYM") != "1":
        pytest.skip("requires the panel fixtures")
    _, manager = workbench
    await page.locator(".env-switch [href='#gym']").click()
    await expect(page.locator("#gym-task option")).to_have_count(14)
    for case in PANEL_TASKS:
        await page.locator("#gym-task").select_option("miniwob-" + case)
        await expect(page.locator(".gym-caption")).to_contain_text("find and click")
        await expect(page.locator("#url")).to_have_text("miniwob://" + case)
        await expect(page.locator(".gym-source img")).to_have_js_property("naturalWidth", 500)
    await page.locator("#gym-task").select_option("miniwob-click-collapsible-2-nodelay")
    await expect(page.locator("#gym-purpose")).to_contain_text("全部收起")
    await page.locator("#launch").click()
    await expect(page.locator("#status")).to_contain_text("验证通过", timeout=60000)
    view, steps = manager.journal.archive(page.url.rsplit("/", 1)[1])
    assert view.result.check.evidence[-1] == "reward=1"
    assert [sum(bool(e.panel_active) for e in step.observation.elements) for step in steps] == [
        0,
        1,
        1,
    ]
    await page.reload()
    await page.locator("[data-pane=decision]").click()
    items = page.locator("#trace .trace-step")
    await expect(items).to_have_count(3)
    for i, title in enumerate(["全部收起", "Section #1 已展开", "Section #2 已展开"]):
        await items.nth(i).click()
        before = page.locator("#inspect .fact").filter(has_text="操作前区域")
        await expect(before).to_contain_text(title)
        links = page.locator("#inspect .fact").filter(has_text="可见链接")
        if i == 0:
            await expect(links).to_have_count(0)
        elif i == 1:
            await expect(links).not_to_contain_text("dignissim")
        else:
            await expect(links).to_contain_text("#6 dignissim")
    await page.locator("[data-pane=elements]").click()
    await expect(page.locator("[data-element='2']")).to_contain_text("已展开")
    await expect(page.locator("[data-element='1']")).to_contain_text("已收起")


@pytest.mark.gym
async def test_read_table_form_explains_inferred_labels_and_pre_action_state(page, workbench):
    import os

    from webpilot.service import gym_info

    if not gym_info().available and os.getenv("WEBPILOT_REQUIRE_GYM") != "1":
        pytest.skip("requires local BrowserGym fixtures")
    _, manager = workbench
    await page.locator(".env-switch [href='#gym']").click()
    await page.locator("#gym-task").select_option("miniwob-read-table-2")
    await page.locator("#launch").click()
    await expect(page.locator("#status")).to_contain_text("验证通过", timeout=60000)
    uid = page.url.rsplit("/", 1)[1]
    view, steps = manager.journal.archive(uid)
    assert view.result.check.evidence == ["browsergym/miniwob.read-table-2", "seed=42", "reward=1"]
    assert [step.observation.form_rows for step in steps] == [5, 5, 5]
    await page.locator("[data-pane=decision]").click()
    items = page.locator("#trace .trace-step")
    await expect(items).to_have_count(3)
    for i, (first, second) in enumerate(
        [("未填", "未填"), ("Female", "未填"), ("Female", "English")]
    ):
        await items.nth(i).click()
        state = page.locator("#inspect .fact").filter(has_text="操作前表单")
        await expect(state).to_contain_text(f"#1 Gender（按同排相邻标签推断） · {first}")
        await expect(state).to_contain_text(f"#2 Language（按同排相邻标签推断） · {second}")


async def test_model_dialog_distinguishes_an_unknown_alias_from_a_ready_model(page):
    status = "mismatch"

    async def probe(route):
        await route.fulfill(json={"status": status})

    await page.route("**/api/model", probe)
    await page.reload()
    await page.locator("[data-policy=model]").click()
    await expect(page.locator("#policy-info")).to_contain_text("未找到模型")
    reuse = page.locator("#reuse-navigation")
    early = page.locator("#stop-on-evidence")
    receipts = page.locator("#finish-from-receipt")
    await expect(receipts).not_to_be_checked()
    await receipts.check()
    await expect(early).not_to_be_checked()
    await expect(reuse).not_to_be_checked()
    await early.check()
    await reuse.check()
    await page.locator("#mode").select_option("dom")
    await expect(reuse).to_have_count(0)
    await expect(early).to_have_count(0)
    await expect(receipts).to_have_count(0)
    await page.locator("#mode").select_option("auto")
    await expect(reuse).to_be_checked()
    await expect(early).to_be_checked()
    await expect(receipts).to_be_checked()
    await expect(page.locator("#launch")).to_be_disabled()
    await page.locator("#model-help").click()
    await expect(page.locator("#model-advice")).to_contain_text("WEBPILOT_MODEL")
    status = "online"
    await page.locator("#recheck").click()
    await expect(page.locator("#model-state")).to_contain_text("已列出目标模型")
    await expect(page.locator("#model-advice")).not_to_contain_text("WEBPILOT_MODEL")
    await page.keyboard.press("Escape")
    await expect(page.locator("#launch")).to_be_enabled()
    await page.locator("#settings").click()
    await page.locator("#criteria summary").click()
    await page.locator("[name=expect_text]").fill("需要单独验证的内容")
    await page.get_by_role("button", name="保存设置").click()
    await expect(receipts).to_be_disabled()
    await expect(receipts).not_to_be_checked()
    await expect(page.locator("#policy-info")).to_contain_text("保留模型作答")
    submitted = []

    async def inspect(route):
        submitted.append(route.request.post_data_json)
        await route.fulfill(status=422, json={"detail": "只检查本次参数，不派发任务"})

    await page.route("**/api/runs", inspect)
    await page.locator("#launch").click()
    await expect(page.locator("#launch")).to_be_enabled()
    assert submitted and submitted[0]["expect_text"] == "需要单独验证的内容"
    assert "finish_from_receipt" not in submitted[0]
    await page.locator("#settings").click()
    await page.locator("[name=expect_text]").fill("")
    await page.get_by_role("button", name="保存设置").click()
    await expect(receipts).to_be_enabled()
    await expect(receipts).to_be_checked()
    await page.locator("#launch").click()
    await expect(page.locator("#launch")).to_be_enabled()
    assert submitted[-1]["finish_from_receipt"]


async def test_gym_incomplete_install_offers_one_copyable_setup_command(
    page, workbench, monkeypatch
):
    from webpilot import service

    def missing(cases):
        raise ValueError("没有安装 BrowserGym")

    monkeypatch.delenv("MINIWOB_URL", raising=False)
    monkeypatch.setattr(service, "check_gym", missing)
    await page.evaluate(
        """() => {
          Object.defineProperty(navigator, "clipboard", {
            configurable: true, value: {writeText: async (text) => { window.copied = text; }}
          });
        }"""
    )
    await page.locator('a[href="#gym"]').click()
    await expect(page.locator("#launch")).to_be_disabled()
    await expect(page.locator(".gym-task .notice")).to_contain_text("BrowserGym 和配套网页")
    await page.locator("#copy-gym-setup").click()
    assert await page.evaluate("window.copied") == "./scripts/setup.sh"
    assert not workbench[1].jobs
    monkeypatch.setenv("MINIWOB_URL", "file:///custom-only/")
    await page.reload()
    await expect(page.locator(".gym-task .notice")).to_contain_text("没有安装 BrowserGym")
    await expect(page.locator("#copy-gym-setup")).to_have_count(0)
    await expect(page.locator("#launch")).to_be_disabled()


async def test_declined_launch_reviews_the_same_text_and_never_resubmits_a_choice(page, workbench):
    _, manager = workbench
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    await page.set_viewport_size({"width": 320, "height": 720})
    field = page.locator("#goal")
    await field.fill("预约周日山野观星，人数")
    await page.locator("#launch").click()
    await expect(page.locator("#modal-title")).to_contain_text("任务未启动")
    await expect(page.locator("#modal")).to_contain_text("人数")
    await page.locator("#review-dismiss").click()
    await expect(field).to_have_value("预约周日山野观星，人数")
    await expect(field).to_be_focused()
    await field.fill("加购两件青湖水壶，250元以内")
    await page.locator("#launch").click()
    await expect(page.locator("#modal [data-draft]")).to_have_count(2)
    await page.locator("#modal [data-draft]").first.click()
    await expect(field).to_have_value("加购两件青湖水壶，合计250元以内")
    await field.fill("先告诉我价格，然后加购两件青湖水壶")
    await page.locator("#launch").click()
    await page.locator("#quote-draft").click()
    await expect(field).to_have_value("只查价：2 件青湖水壶")
    assert await page.evaluate("sessionStorage.getItem('webpilot.unacknowledged')") is None
    assert len(posts) == 3 and all(url.endswith("/api/runs") for url in posts)
    assert not manager.jobs and not manager.journal.recent()


async def test_late_refusal_does_not_open_a_dialog_over_newer_edits(page, workbench):
    intercepted = asyncio.Event()
    release = asyncio.Event()

    async def delay(route):
        response = await route.fetch()
        intercepted.set()
        await release.wait()
        await route.fulfill(response=response)

    await page.route("**/api/runs", delay)
    field = page.locator("#goal")
    await field.fill("加购青湖水壶，数量")
    await page.locator("#launch").click()
    try:
        await asyncio.wait_for(intercepted.wait(), timeout=10)
        await field.fill("只查价：一件青湖水壶")
    finally:
        release.set()
    await expect(page.locator("#launch")).to_be_enabled()
    await expect(page.locator("#modal")).not_to_be_visible()
    await expect(field).to_have_value("只查价：一件青湖水壶")
    assert not workbench[1].journal.recent()


async def test_quote_draft_and_example_do_not_commit_or_drop_budget_scope(page, workbench):
    _, manager = workbench
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    goal = page.locator("#goal")
    await page.set_viewport_size({"width": 320, "height": 740})
    for initial, quote in (
        ("加购两件青湖水壶的价格", "只查价：2 件青湖水壶"),
        ("先告诉我单价，然后加购两件青湖水壶", "只查价：2 件青湖水壶"),
        ("请加购两件青湖水壶，单价低于 130 元", "只查价：2 件青湖水壶，单价不超过 129 元"),
        ("加购两件青湖水壶，共 250 元以内", "只查价：2 件青湖水壶，合计不超过 250 元"),
    ):
        await goal.fill(initial)
        await page.locator("#inspect-goal").click()
        await expect(page.locator("#quote-draft")).to_contain_text(quote)
        assert await page.locator("#modal").evaluate("m => m.scrollWidth <= m.clientWidth")
        await page.locator("#quote-draft").click()
        await expect(goal).to_be_focused()
        await expect(goal).to_have_value(quote)
        await page.locator("#inspect-goal").click()
        await expect(page.locator(".goal-summary")).to_contain_text("只读查价")
        await expect(page.locator("#quote-draft")).to_have_count(0)
        await page.locator("#review-dismiss").click()
    await page.locator("#all-examples").click()
    await page.locator(".practice summary").click()
    assert await page.locator("#modal").evaluate("m => m.scrollWidth <= m.clientWidth")
    await page.locator("#quote-example").click()
    await expect(goal).to_have_value("只查价：2 件青湖水壶，合计不超过 250 元")
    assert len(posts) == 8 and all(url.endswith("/api/lab/preview") for url in posts)
    assert not manager.jobs and not manager.journal.recent()
    await page.locator("#launch").click()
    await expect(page.locator("#outcome .verdicts")).to_be_visible(timeout=30000)
    await expect(page.locator("#outcome")).to_contain_text("超出合计上限 8 元")
    await expect(page.locator("#status")).to_contain_text("验证通过")
    view = manager.journal.get(page.url.rsplit("/", 1)[-1])
    assert view.result.check.assessment.commits == 0
    assert view.request.scenario is None and view.result.metrics.usage.calls == 0


async def test_budget_examples_change_only_the_cap_and_keep_a_supported_stop_distinct(
    page, workbench
):
    _, manager = workbench
    goals = []
    for cap in (250, 258):
        await page.locator("#all-examples").click()
        await page.locator(".practice summary").click()
        await page.locator(f"[data-cap='{cap}']").click()
        goals.append(await page.locator("#goal").input_value())
        await page.locator("#launch").click()
        await expect(page.locator("#outcome .verdicts")).to_be_visible(timeout=30000)
        uid = page.url.rsplit("/", 1)[-1]
        view = manager.journal.get(uid)
        assert view.request.scenario is None
        a = view.result.check.assessment
        assert a.commits == int(cap == 258)
        if cap == 250:
            assert a.stop_reason and not view.result.check.passed
            await expect(page.locator(".constraint-note")).to_contain_text("0 次业务写入")
            await expect(page.locator("#outcome")).to_contain_text("条件不满足，已停止")
            await expect(page.locator("#status")).to_contain_text("已停止")
            await page.locator("#edit").click()
        else:
            assert view.result.check.passed and not a.stop_reason
            await expect(page.locator("#status")).to_contain_text("验证通过")
            await expect(page.locator(".event-log")).to_contain_text("1 次写入")
    assert goals[0].replace("250", "258") == goals[1]


async def test_limited_order_draft_previews_runs_and_replays_without_codes(page, workbench):
    _, manager = workbench
    await page.set_viewport_size({"width": 360, "height": 780})
    await page.locator("#all-examples").click()
    await page.locator(".practice summary").click()
    await page.get_by_role("button", name="只查物流状态").click()
    await expect(page.locator("#goal")).to_have_value("只查订单 QY-1042 的物流状态，别显示取件码。")
    await page.locator("#inspect-goal").click()
    await expect(page.locator("#modal")).to_contain_text("本次不读取取件码")
    assert await page.locator("#modal").evaluate("el => el.scrollWidth <= el.clientWidth")
    assert not manager.journal.recent()
    await page.get_by_role("button", name="返回编辑").click()
    await page.locator("#launch").click()
    await expect(page.locator("#outcome .verdicts")).to_be_visible(timeout=30000)
    uid = page.url.rsplit("/", 1)[-1]
    view = manager.journal.get(uid)
    assert view.request.scenario is None and view.result.check.passed
    assert view.result.check.evidence == ["QY-1042", "派送中"]
    await page.reload()
    await expect(page.locator("#outcome")).to_contain_text("派送中")
    await expect(page.locator("#outcome")).not_to_contain_text("取件码")
    for width in (1024, 740, 480, 320):
        await page.set_viewport_size({"width": width, "height": 780})
        await expect(page.locator("#open-summary")).to_be_visible()
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator("#open-summary").click()
    await expect(page.locator("#modal")).to_contain_text("可能包含敏感信息")
    assert await page.locator("#modal").evaluate("el => el.scrollWidth <= el.clientWidth")
    async with page.expect_popup() as opened:
        await page.locator("#view-summary").click()
    preview = await opened.value
    await preview.set_viewport_size({"width": 320, "height": 780})
    await expect(preview.locator("h1")).to_have_text("统计摘要")
    await expect(preview.locator("tbody tr")).to_have_count(view.metrics.steps)
    assert await preview.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await preview.close()
    async with page.expect_download() as ready:
        await page.locator("#save-summary").click()
    download = await ready.value
    assert download.suggested_filename == "webpilot-summary.html"
    html = (await download.path()).read_text()
    assert "验证通过" in html and "统计摘要" in html
    assert all(
        term not in html for term in (uid, "QY-1042", "派送中", "取件码", "<script", "data:")
    )


async def test_waiting_view_links_to_the_blocked_confirmation_and_keeps_its_own_run(
    page, workbench
):
    base, manager = workbench
    await page.set_viewport_size({"width": 360, "height": 800})
    # Hold one of two permits. The other is occupied by a real confirmation.
    async with manager._permits:
        first = manager.submit(RunRequest(scenario="lantern", confirm_writes=True))
        queued = manager.submit(RunRequest(scenario="compare"))
        path = base + "/#run/" + queued.id
        await page.goto(path)
        notice = page.locator("#waiting-live")
        await expect(notice).to_contain_text("等待执行空位")
        prompt = notice.locator('a[href="#history/approval"]')
        await expect(prompt).to_contain_text("1 项等待我确认", timeout=30000)
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        snapshot = await page.request.get(base + "/api/runs/" + queued.id)
        info = await snapshot.json()
        assert info["waiting"] == {
            "reason": "capacity",
            "capacity": 2,
            "paused": 1,
            "awaiting_approval": 1,
        }
        assert "ticket" not in await snapshot.text() and first.id not in await snapshot.text()
        await prompt.click()
        await expect(page.locator("#filter")).to_have_value("approval")
        await expect(page.locator(f'.task-name a[href="#run/{first.id}"]')).to_be_visible()
        await page.reload()
        await expect(page.locator("#filter")).to_have_value("approval")
        await page.go_back()
        await expect(page).to_have_url(path)
        await expect(prompt).to_be_visible()
        await manager.control(first.id, "cancel")
        await expect(page.locator("#status")).to_contain_text("验证通过", timeout=30000)
        await expect(notice).not_to_be_visible()
        assert manager.journal.get(first.id).status == Status.CANCELLED
        assert manager.journal.get(queued.id).status == Status.SUCCEEDED
        assert len(manager.journal.recent()) == 2


async def test_late_live_snapshots_do_not_hide_approval_or_replace_a_completed_run(page, workbench):
    """Deliver a stale refresh while the browser is still downloading missing steps."""
    from webpilot.models import Metrics
    from webpilot.web.trace import read_trace

    base, _ = workbench
    final, steps = await asyncio.to_thread(read_trace, ROOT / "docs/examples/status-v5.zip")
    live = final.model_dump(mode="json")
    path = f"{base}/api/runs/{final.id}"
    queued = {
        **live,
        "revision": 1,
        "status": "queued",
        "result": None,
        "metrics": Metrics().model_dump(),
    }
    waiting = {"reason": "model", "capacity": 2, "paused": 0, "awaiting_approval": 0}
    first = {"run": queued, "pending": None, "waiting": waiting, "sequence": 1}
    in_progress = {
        "run": {
            **queued,
            "revision": 2,
            "status": "running",
            "metrics": Metrics(steps=1).model_dump(),
        },
        "pending": None,
        "sequence": 4,
    }
    in_flight = asyncio.Event()
    release = asyncio.Event()

    async def delay(route):
        in_flight.set()
        await release.wait()
        await route.fulfill(json=[{**s.model_dump(mode="json"), "frame": None} for s in steps])

    await page.route(path, lambda r: r.fulfill(json=first))
    await page.route(path + "/steps?*", delay)
    await page.evaluate("""() => {
      window.EventSource = class extends EventTarget {
        constructor() {
          super();
          window.deliver = data => { this.onmessage({data: JSON.stringify(data)}); };
        }
        close() {}
      };
    }""")
    await page.evaluate("id => { location.hash = 'run/' + id }", final.id)
    # Wait for the first visible snapshot. Polling a string expression can violate
    # the workbench CSP on Chromium before the event stream has been installed.
    await expect(page.locator("#waiting-live")).to_contain_text("等待模型空闲")
    proposal = {**first, "sequence": 3, "waiting": {**waiting, "paused": 1, "awaiting_approval": 1}}
    await page.evaluate("list => list.forEach(deliver)", [proposal, {**first, "sequence": 2}])
    await expect(page.locator("#waiting-live")).to_contain_text("1 项等待我确认")
    try:
        await page.evaluate("event => deliver(event)", in_progress)
        await asyncio.wait_for(in_flight.wait(), timeout=10)
        await page.evaluate(
            "list => list.forEach(deliver)", [{"run": live, "pending": None}, in_progress]
        )
    finally:
        release.set()
    await expect(page.locator("#status")).to_contain_text("验证通过")
    await expect(page.locator("#waiting-live")).not_to_be_visible()
    await expect(page.locator(".trace-step")).to_have_count(len(steps))


async def test_explicit_instruction_preview_never_submits_or_alters_the_draft(page, workbench):
    _, manager = workbench
    submitted = []
    page.on("request", lambda e: submitted.append(e.url) if e.method == "POST" else None)
    preview = page.get_by_role("button", name="核对指令", exact=True)
    field = page.locator("#goal")
    await page.locator("#clear").click()
    await expect(preview).to_be_disabled()
    for width, goal, expected in (
        (1366, "将两件青湖水壶加购，总计不超过240元", "240 元（2 件共计）"),
        (390, "预约周六山野观星 2 人", "停止，不换场次"),
        (320, "只查一下周日预约山野观星需要什么", "不允许加购、用券或预约"),
    ):
        await page.set_viewport_size({"width": width, "height": 800})
        await field.fill(goal)
        await preview.click()
        await expect(page.locator("#modal")).to_contain_text(expected)
        assert await page.locator("#modal").evaluate("el => el.scrollWidth <= el.clientWidth")
        await page.get_by_role("button", name="返回编辑").click()
        await expect(field).to_be_focused()
        await expect(field).to_have_value(goal)
    assert len(submitted) == 3 and all(url.endswith("/api/lab/preview") for url in submitted)
    assert not manager.jobs and not manager.journal.recent()


async def test_ambiguous_price_choices_only_edit_a_draft_and_keep_other_words(page, workbench):
    _, manager = workbench
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    field = page.locator("#goal")
    review = page.locator("#inspect-goal")
    modal = page.locator("#modal")
    text = "  请加购两件青湖水壶，250 元以内。 "
    await field.fill(text)
    await review.click()
    await expect(modal).to_contain_text("2 件合计，还是按每件")
    await expect(modal).to_contain_text("不允许加购")
    await expect(modal.locator("[data-draft]")).to_have_count(2)
    await page.get_by_role("button", name="返回编辑").click()
    await expect(field).to_have_value(text)
    for index, width, label, expected in [
        (0, 320, "合计", "合计上限"),
        (1, 1280, "单价", "单价上限"),
    ]:
        await page.set_viewport_size({"width": width, "height": 750})
        await field.fill(text)
        await review.click()
        choice = modal.locator("[data-draft]").nth(index)
        await expect(choice).to_contain_text("500 元" if index else "250 元")
        assert await modal.evaluate("el=>el.scrollWidth<=el.clientWidth")
        await choice.focus()
        await choice.press("Enter")
        await expect(modal).not_to_be_visible()
        await expect(field).to_have_value(text.replace("250", label + "250"))
        await expect(field).to_be_focused()
        await review.click()
        await expect(modal).to_contain_text(expected)
        await expect(modal.locator("[data-draft]")).to_have_count(0)
        await page.get_by_role("button", name="返回编辑").click()
    assert len(posts) == 5 and all(path.endswith("/api/lab/preview") for path in posts)
    assert not manager.jobs and not manager.journal.recent()


async def test_cited_fact_round_trip_from_context_to_the_original_page(page, workbench, tmp_path):
    from webpilot.web.replay import export
    from webpilot.web.trace import read_trace

    _, manager = workbench
    await page.locator("#all-examples").click()
    await page.locator("[data-key=coupon]").click()
    await page.locator("#launch").click()
    await expect(page.locator("#status")).to_contain_text("验证通过", timeout=40000)
    uid = page.url.rsplit("/", 1)[-1]
    bundle = tmp_path / "coupon.zip"
    bundle.write_bytes(export(manager.journal, uid, "zip"))
    view, records = read_trace(bundle)
    assert view.result.check.passed
    source = next(r for r in records[-1].context.sources if "优惠码" in r.quote)
    assert source.step < len(records) and source.quote in records[source.step - 1].observation.text
    for index in range(2):
        if index:
            replay = tmp_path / "coupon.html"
            replay.write_bytes(export(manager.journal, uid, "html"))
            await page.goto(replay.as_uri())
            await page.locator("#trace .trace-step").last.click()
        await page.locator("[data-pane=context]").click()
        found = page.locator("[data-source-step]").filter(has_text=source.quote).first
        await expect(found).to_be_visible()
        await found.click()
        await expect(page.locator("#counter")).to_contain_text(f"{source.step} /")
        await expect(page.locator("#inspect .raw")).to_contain_text(source.quote)
        await page.locator("#back-to-caller").click()
        await expect(page.locator("#counter")).to_contain_text(f"{len(records)} /")
        await expect(found).to_be_visible()


@pytest.mark.parametrize(
    "workbench", [Path(__file__).resolve().parents[2] / "reports"], indirect=True
)
async def test_seed_and_budget_from_price_study_only_create_a_local_preview(page, workbench):
    root, manager = workbench
    posts = []
    page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
    await page.goto(root + "/reliability#instructions?group=prices&case=same")
    await page.locator(".price-task [data-example-seed]").click()
    await expect(page.locator(".goal-summary")).to_contain_text("只读查价")
    await expect(page.locator(".goal-summary")).to_contain_text("380 元")
    assert await page.evaluate("sessionStorage.getItem('webpilot.example')") is None
    await page.locator("#review-dismiss").click()
    await expect(page.locator("#goal")).to_have_value("只查价：3件云杉日行包，单价不超过380元")
    await expect(page.locator('[data-policy="local"]')).to_have_attribute("aria-pressed", "true")
    await page.locator("#settings").click()
    await expect(page.locator('input[name="seed"]')).to_have_value("6421")
    assert posts == [root + "/api/lab/preview"] and not manager.jobs


@pytest.mark.parametrize("after_click", [False, True])
async def test_pause_near_dispatch_explains_whether_submit_started(
    page, workbench, monkeypatch, after_click
):
    root, manager = workbench
    original = Locator.click
    reached = asyncio.Event()
    finish = asyncio.Event()
    clicks = 0

    async def block_at_boundary(locator, **options):
        nonlocal clicks
        add = (
            locator.page.url.endswith("/product/dawn")
            and await locator.get_attribute("id") == "add"
        )
        await original(locator, **options)
        if not add:
            return
        trial = bool(options.get("trial"))
        if not trial:
            clicks += 1
        if after_click != trial:
            reached.set()
            await finish.wait()

    monkeypatch.setattr(Locator, "click", block_at_boundary)
    entry = manager.submit(RunRequest(scenario="lantern"))
    await asyncio.wait_for(reached.wait(), 12)
    await page.set_viewport_size({"width": 375, "height": 820})
    await page.goto(root + "/#run/" + entry.id)
    await page.locator("[data-command=pause]").click()
    await expect(page.locator("#status")).to_contain_text("已暂停")
    if not after_click:
        finish.set()
    prompt = page.locator("#write-live")
    text = "正在核对回执" if after_click else "尚未发出"
    await expect(prompt).to_contain_text(text)
    await expect(prompt).to_be_visible()
    assert clicks == int(after_click)
    await page.reload()
    await expect(prompt).to_contain_text(text)
    await expect(prompt).to_be_visible()
    assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    if after_click:
        await page.locator("[data-command=cancel]").click()
        await expect(page.locator("dialog")).to_contain_text("终止不会撤回操作")
        await page.locator("#dismiss").click()
        finish.set()
        await expect(prompt).to_be_hidden()
        await expect(page.locator("#status")).to_contain_text("已暂停")
    await page.locator("[data-command=resume]").click()
    await expect(page.locator("#again")).to_be_visible(timeout=12000)
    await expect(prompt).to_be_hidden()
    assert manager.journal.get(entry.id).status == Status.SUCCEEDED and clicks == 1


async def test_timeout_after_approval_explains_no_dispatch_and_requires_new_consent(
    page, workbench, monkeypatch
):
    _, manager = workbench
    original = Locator.click
    interrupt = False

    async def delayed(locator, *args, **kwargs):
        nonlocal interrupt
        if interrupt and kwargs.get("trial"):
            interrupt = False
            raise PlaywrightTimeout("test-only delayed preflight")
        return await original(locator, *args, **kwargs)

    monkeypatch.setattr(Locator, "click", delayed)
    view = manager.submit(RunRequest(scenario="lantern", confirm_writes=True, pace_ms=0))
    await page.evaluate("(id) => location.hash = 'run/'+id", view.id)
    prompt = page.locator("#write-live")
    approve = page.locator('[data-command="approve"]')
    await expect(approve).to_be_visible(timeout=16000)
    initial = manager.live(view.id).pending
    grant = Approval(index=initial.index, ticket=initial.write.ticket)
    interrupt = True
    await approve.click()
    await expect(prompt.locator(".write-retry")).to_contain_text("检查超时", timeout=16000)
    await expect(prompt).to_contain_text(f"第 {grant.index} 步")
    await expect(prompt).to_contain_text("没有发出")
    assert not interrupt
    current = manager.live(view.id).pending
    assert current.index > grant.index and current.write.ticket != grant.ticket
    with pytest.raises(Conflict):
        manager.approve(view.id, grant)
    result = manager.journal.steps(view.id)[grant.index - 1].outcome
    assert result.code == "not_sent" and result.effect.status == "not_sent"
    assert result.effect.interruption == "timeout" and not result.effect.approval
    assert "确认后复核超时" in result.detail and "页面已变化" not in result.detail
    assert "test-only" not in result.detail
    await page.reload()
    await expect(prompt.locator(".write-retry")).to_contain_text("检查超时")
    await approve.click()
    await expect(page.locator("#again")).to_be_visible(timeout=16000)
    finished = manager.journal.get(view.id).result
    assert finished.status == Status.SUCCEEDED and finished.check.assessment.commits == 1


async def test_approval_ui_keeps_distinct_prompts_after_refresh_and_lost_reply(page, workbench):
    _, manager = workbench
    received = []

    async def lose_one_response(route):
        reply = await route.fetch()
        received.append(route.request.post_data_json)
        if len(received) == 1:
            await route.abort()
        else:
            await route.fulfill(response=reply)

    await page.route("**/api/runs/*/approve", lose_one_response)
    await page.locator("#all-examples").click()
    await page.locator("[data-key=coupon]").click()
    await page.locator("#inspect-goal").click()
    await page.locator("#review-confirm").check()
    await page.locator("#review-dismiss").click()
    await expect(page.locator("#launch")).to_contain_text("逐次确认")
    await page.locator("#settings").click()
    await expect(page.locator("[name=confirm_writes]")).to_be_checked()
    await page.locator("[name=pace_ms]").fill("0")
    await page.locator("#preferences [type=submit]").click()
    await page.locator("#launch").click()
    await expect(page.locator("#status")).to_contain_text("待确认", timeout=16000)
    uid = page.url.split("/")[-1]
    status = page.locator("#write-live")
    await expect(status).to_contain_text("加购岩脊登山杖 2 件")
    await expect(status).to_contain_text("本次合计 438 元")
    await expect(page.locator("[data-command=resume],[data-command=step]")).to_have_count(0)
    assert not any(s.outcome.effect for s in manager.journal.steps(uid))
    await page.reload()
    await expect(status).to_contain_text("本次合计 438 元")
    await page.evaluate("location.hash='history'")
    await page.locator("#filter").select_option("approval")
    await expect(page.locator(".history-status")).to_contain_text("待确认")
    await page.get_by_role("link", name="去核对").click()
    await expect(status).to_contain_text("本次合计 438 元")
    approval = page.locator("[data-command=approve]")
    clock = page.locator("#write-clock")
    await expect(clock).to_contain_text("约剩")
    await expect(clock).not_to_have_text(await clock.inner_text(), timeout=3000)
    await approval.click()
    await expect(status).to_contain_text("减免 60 元", timeout=12000)
    await expect(status).to_contain_text("应付 378 元")
    assert len(received) == 1
    token = received[0]["ticket"]
    assert token not in page.url
    assert not await page.evaluate(
        "id=>JSON.stringify(sessionStorage).includes(id)||JSON.stringify(localStorage).includes(id)",
        token,
    )
    assert token not in await page.content()
    await page.set_viewport_size({"width": 360, "height": 720})
    await expect(approval).to_have_text("仅确认本次")
    await expect(approval).to_be_in_viewport(ratio=1)
    await page.locator("#write-page").click()
    await expect(page.locator("#expand")).to_be_focused()
    await expect(page.locator("#channel")).to_have_text("待确认")
    await page.locator("#expand").click()
    await expect(page.locator("dialog .viewport img")).to_be_visible()
    await page.keyboard.press("Escape")
    assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    await approval.click()
    await expect(page.locator("#again")).to_be_visible(timeout=14000)
    assert len(received) == 2 and token != received[1]["ticket"]
    result = manager.journal.get(uid).result
    assert result.status == Status.SUCCEEDED and result.check.assessment.commits == 2
    await page.locator('#trace [data-index="5"]').click()
    await expect(page.locator(".facts")).to_contain_text("提交前确认")
    await expect(page.locator(".facts")).to_contain_text("计入本步耗时")
    await expect(page.locator(".facts")).to_contain_text("本次合计 438 元")
    await page.locator("#edit").click()
    await page.locator("#settings").click()
    await expect(page.locator("[name=confirm_writes]")).to_be_checked()
    await page.locator("#reset").click()
    await page.locator("#preferences [type=submit]").click()
    await expect(page.locator("#launch")).not_to_contain_text("逐次确认")
