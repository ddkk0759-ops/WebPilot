"""End-to-end checks of the portable tour, with no network or model access."""

import importlib
import sys
from pathlib import Path

import pytest
from playwright.async_api import expect

ROOT = Path(__file__).resolve().parents[2]
BUNDLED = ROOT / "docs" / "index.html"


@pytest.fixture
def tour(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("build_tour")


def test_tour_matches_actual_recordings_and_footage(tour, tmp_path):
    story = tour.assemble()
    assert len(story["scenes"]) == 17
    assert [row["start"] for row in story["chapters"]] == [0, 4, 7, 10, 15]
    assert sum(s["duration"] for s in story["scenes"]) == 80
    assert [m["passed"] for m in story["experiment"]["modes"]] == [20, 20]
    assert story["scenes"][1]["target"] == 11
    assert story["scenes"][5]["compressed"] == 2
    assert BUNDLED.read_text(encoding="utf-8") == tour.build(story)
    video = importlib.import_module("record_tour")
    frames, seconds = video.timeline(tmp_path, story)
    assert len(frames) == len(story["scenes"])
    assert seconds == 80
    metadata = (tmp_path / "chapters.txt").read_text(encoding="utf-8")
    assert metadata.count("[CHAPTER]") == 5 and "END=80000" in metadata


def test_brief_matches_the_published_benchmarks(tour):
    brief = importlib.import_module("build_brief")
    page = (ROOT / "docs/brief.html").read_text(encoding="utf-8")
    assert page == brief.build()
    assert "%%" not in page and "43.9%" in page
    assert all(value in page for value in ("41.3%", "64.7%", "336 次暂不作答", "5 → 0 次误交"))
    pdf = (ROOT / "output/pdf/WebPilot.pdf").read_bytes()
    brief.verify_pdf(pdf, page)
    with pytest.raises(ValueError, match="公开链接"):
        brief.verify_pdf(pdf.replace(b"workshop/", b"another/"), page)
    with pytest.raises(ValueError, match="单页"):
        brief.verify_pdf(pdf + pdf, page)


@pytest.mark.browser
async def test_portable_brief_and_tour_fit_and_link_offline(browser):
    page = await browser.new_page(offline=True)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    page.set_default_timeout(5000)
    for name in ["index", "brief"]:
        await page.goto((BUNDLED.parent / f"{name}.html").as_uri())
        await page.evaluate("Promise.all([...document.images].map(i => i.decode()))")
        for link in await page.locator("a[href]").all():
            href = await link.get_attribute("href")
            target = (BUNDLED.parent / href.split("#")[0]).resolve()
            assert target.is_file() and target.is_relative_to(BUNDLED.parent)
        for width in [320, 390, 560, 600, 730, 768, 950, 1280]:
            await page.set_viewport_size({"width": width, "height": 800})
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if name == "brief":
                assert await page.locator(".table").evaluate("e=>e.scrollWidth<=e.clientWidth")
                await expect(page.locator(".checks a")).to_have_count(4)
    await expect(page.locator("tbody tr")).to_have_count(4)
    await expect(page.locator("tbody tr").nth(2)).to_contain_text("MiniWoB++")
    await page.emulate_media(media="print")
    await expect(page.locator("footer .screen")).to_be_hidden()
    await expect(page.locator("footer .print")).to_be_visible()
    assert not errors
    await page.close()


def test_tour_refuses_substitutions_and_existing_files(tour, tmp_path, monkeypatch, capsys):
    view, steps = tour.recording(tour.DEMOS / "color.html")
    steps[1].decision.action.target = 1
    with pytest.raises(ValueError, match="与讲解文字不一致"):
        tour.verify_narrative("color", view, steps)
    file = tmp_path / "tour.html"
    file.write_text("leave this in place")
    with pytest.raises(ValueError, match="缺少回放数据"):
        tour.recording(file)
    monkeypatch.setattr(sys, "argv", ["build_tour.py", "--out", str(file)])
    with pytest.raises(SystemExit) as error:
        tour.main()
    assert error.value.code == 2
    assert file.name in capsys.readouterr().err
    assert file.read_text() == "leave this in place"


@pytest.mark.browser
async def test_tour_navigation_and_metrics_offline(browser):
    page = await browser.new_page(offline=True, viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    await page.goto(f"{BUNDLED.as_uri()}#coupon")
    await expect(page.locator("#edition")).to_have_text("离线导览 · 80 秒")
    await expect(page.locator("#headline")).to_contain_text("标签页")
    await page.keyboard.press("ArrowRight")
    await expect(page.locator("#headline")).to_contain_text("六步")
    await expect(page.locator("#full")).to_have_attribute("href", "demos/coupon.html")
    await page.locator('[data-chapter="4"]').click()
    await expect(page.locator("#view")).to_contain_text("finish")
    await expect(page.locator("#view")).to_contain_text("stop")
    await expect(page.locator("#full")).to_have_attribute(
        "href", "report.html#reports/lab-model/pair/lab-model.fusion/lab-model.auto/compare/13"
    )
    await page.locator("#full").click()
    await expect(page.locator("#trial-details")).to_contain_text("stop")
    await expect(page.locator("#trial-details")).to_contain_text("130")
    await page.locator("[data-trial='1']").click()
    await expect(page.locator("#trial-details")).to_contain_text("验证通过")
    await page.go_back()
    await expect(page.locator("#headline")).to_contain_text("不同的结果")
    await page.locator("#next").click()
    await expect(page.locator("#details")).to_contain_text("41.5%")
    await expect(page.locator("#next")).to_be_disabled()
    await expect(page.locator("#full")).to_have_attribute("href", "report.html#reports/lab-model")
    await page.locator("#seek").fill("80")
    await expect(page.locator("#toggle")).to_have_attribute("aria-label", "重新播放")
    await page.locator("#toggle").click()
    await expect(page.locator("#headline")).to_contain_text("指令")
    await expect(page.locator("#toggle")).to_have_attribute("aria-label", "暂停")
    await page.locator("#toggle").click()
    await page.locator("#seek").fill("5")
    await expect(page.locator("#copy")).to_contain_text("控件 #11")
    await expect(page.locator("#view img")).to_be_visible()
    await page.evaluate("document.querySelector('#view img').decode()")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors


@pytest.mark.browser
async def test_bundled_trajectories_are_interactive_and_fully_offline(browser):
    page = await browser.new_page(offline=True, viewport={"width": 1280, "height": 800})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    page.set_default_timeout(6000)
    files = sorted((ROOT / "docs" / "demos").glob("*.html"))
    assert {"color", "booking", "coupon", "recovery"} <= {file.stem for file in files}
    for file in files:
        await page.goto(file.as_uri())
        await expect(page.locator("#trace [data-index='1']")).to_have_attribute(
            "aria-pressed", "true"
        )
        await expect(page.locator("#viewport img")).to_be_visible()
        for name in ("context", "dom", "ax", "cost", "decision", "elements"):
            await page.locator(f'[data-pane="{name}"]').click()
            await expect(page.locator("#inspect")).to_have_attribute("data-current-pane", name)
            assert await page.locator("#inspect").inner_text()
        if file.stem == "ax-link":
            await expect(page.locator("#inspect")).to_contain_text("没有可用控件")
            await expect(page.locator(".element")).to_have_count(0)
            await page.locator("#expand").click()
            await expect(page.locator("dialog img")).to_be_visible()
        else:
            item = page.locator(".element:enabled").first
            key = await item.get_attribute("data-element")
            await item.click()
            await expect(page.locator("#viewport .target b")).to_have_text("#" + key)
            await page.locator("#expand").click()
            await expect(page.locator("dialog .target b")).to_have_text("#" + key)
        await page.keyboard.press("Escape")
        final = await page.locator("#scrubber").get_attribute("max")
        if final != "1":
            await page.keyboard.press("ArrowRight")
            await expect(page.locator("#scrubber")).to_have_value("2")
            await page.locator("#prev").click()
            await expect(page.locator("#scrubber")).to_have_value("1")
        else:
            assert file.stem == "ax-link"
        await page.locator("#scrubber").fill(final)
        await expect(page.locator("#next")).to_be_disabled()
        await page.set_viewport_size({"width": 360, "height": 780})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await page.set_viewport_size({"width": 1280, "height": 800})
    await page.close()
    assert not errors


@pytest.mark.browser
async def test_pair_shortcuts_only_suggest_compatible_revisions(browser, tmp_path):
    """Use temporary metadata variants to exercise matching, never write to reports/."""
    from datetime import timedelta

    from webpilot.eval.report import Report
    from webpilot.web.replay import report_html

    report = Report.model_validate_json((ROOT / "reports/lab-model/report.json").read_bytes())
    older = report.model_copy(deep=True)
    older.manifest.fingerprint = "0" * 64
    older.finished_at -= timedelta(hours=1)
    different = report.model_copy(deep=True)
    different.manifest.fingerprint = "2" * 64
    different.manifest.runtime["temperature"] = "1.5"
    different.finished_at -= timedelta(minutes=1)
    archive = tmp_path / "paired.html"
    archive.write_bytes(report_html({"current": report, "older": older, "other": different}))

    page = await browser.new_page(offline=True, viewport={"width": 320, "height": 740})
    page.set_default_timeout(5000)
    await page.goto(archive.as_uri())
    await expect(page.locator("#switch-pair")).to_contain_text("-41.5%")
    await expect(page.locator("#version-pair")).to_contain_text("000000 → fa762e")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator("#version-pair").click()
    await expect(page.locator("#pair-summary")).to_contain_text("24 对样本")
    await expect(page.locator("#pair-summary")).to_contain_text("源码版本不同")
    await expect(page.locator("#base-group option:checked")).to_contain_text("older")
    await expect(page.locator("#new-group option:checked")).to_contain_text("current")
    await page.locator("#switch-pair").click()
    await expect(page.locator("#paired-table")).to_contain_text("-41.5%")
    await page.goto(archive.as_uri() + "#reports/older/pair/older.auto/current.auto")
    await expect(page.locator("#base-group option:checked")).to_contain_text("older")
    await expect(page.locator("#paired summary")).to_be_focused()
    await expect(page.locator("#paired")).to_be_in_viewport()
    await page.locator("#report").select_option("other")
    await expect(page.locator("#version-pair")).to_have_count(0)
    await page.close()


@pytest.mark.browser
async def test_thresholds_track_actual_successes_and_restore_the_filter(browser, tmp_path):
    from webpilot.eval.report import Report
    from webpilot.web.replay import report_html

    reports = {
        name: Report.model_validate_json((ROOT / f"reports/{name}/report.json").read_bytes())
        for name in ("lab-model", "lab-local")
    }
    archive = tmp_path / "budget.html"
    archive.write_bytes(report_html(reports))
    page = await browser.new_page(offline=True, viewport={"width": 390, "height": 844})
    anchor = archive.as_uri() + "#reports/lab-model/limit/"
    await page.goto(anchor + "tokens/7000")
    await expect(page.locator("#thresholds summary")).to_be_focused()
    await expect(page.locator("#cut-chart")).to_be_visible()
    await expect(page.locator("#cut-value")).to_have_value("7000")
    await page.locator("#cut-open").click()
    await expect(page.locator("#trial-details")).to_be_visible()
    await page.keyboard.press("Escape")
    await expect(page).to_have_url(anchor + "tokens/7000")

    for field, cut, expected in [
        ("tokens", 7000, [14, 12, 8, 3]),
        ("steps", 6, [13, 10, 6, 10]),
        ("replans", 0, [16, 14, 9, 15]),
        ("seconds", 30, [6, 6, 3, 1]),
    ]:
        await page.locator("#cut-field").select_option(field)
        await page.locator("#cut-value").fill(str(cut))
        await page.locator("#cut-value").press("Tab")
        for mode, n in zip(("auto", "dom", "ax", "fusion"), expected, strict=True):
            await expect(page.locator(f"[data-cut-mode={mode}]")).to_contain_text(f"{n} / 24")
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator("#cut-range").press("End")
    await expect(page.locator("#cut-late")).to_be_hidden()
    await page.goto(anchor + "steps/1.2")
    await expect(page.locator("#report-warning")).to_be_visible()
    await page.locator("#report").select_option("lab-local")
    await page.locator("#thresholds summary").click()
    await expect(page.locator("#cut-field option[value=tokens]")).to_have_count(0)
    await page.close()


@pytest.mark.browser
async def test_offline_target_inspector_replays_one_state_across_modalities(browser):
    page = await browser.new_page(offline=True, viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    page.set_default_timeout(5000)
    doc = (BUNDLED.parent / "targets.html").as_uri()
    await page.goto(doc + "#click-link/13/ax")
    photo = await page.locator("#photo").get_attribute("src")
    await expect(page.locator("#finding")).to_contain_text("没有")
    await expect(page.locator("#ax-role")).to_have_text("generic")
    await expect(page.locator("#list [data-id]")).to_have_count(0)
    await expect(page.locator("#outline")).to_have_class("outline missing")
    await page.locator(".suggest").press("Enter")
    await expect(page.locator("[data-mode=auto]")).to_be_focused()
    await expect(page.locator("#finding")).to_contain_text("#6")
    await expect(page.locator("#list [data-id]")).to_have_count(10)
    await page.locator("#list [data-id='1']").click()
    await expect(page.locator("#mark")).to_contain_text("#1")
    await page.locator("#reset").click()
    await expect(page.locator("#list [data-id='6']")).to_be_focused()
    await expect(page.locator("#mark")).to_contain_text("#6")
    await page.locator("[data-mode=dom]").click()
    await expect(page.locator("#photo")).to_have_attribute("src", photo)
    await expect(page.locator("#pair")).to_have_attribute(
        "href",
        "report.html#reports/miniwob-optimized/pair/miniwob-optimized.ax/miniwob-optimized.auto/click-link/13",
    )
    await page.locator("#zoom").click()
    await expect(page.locator(".workspace.full")).to_be_visible()
    await page.locator("[data-task=click-button]").click()
    await page.locator("[data-seed='19']").click()
    await page.locator("[data-mode=ax]").click()
    await expect(page).to_have_url(doc + "#click-button/19/ax")
    await page.reload()
    await expect(page.locator("#tag")).to_have_text("<button>")
    await expect(page.locator("#ax-role")).to_have_text("button")
    await expect(page.locator("#pair")).to_have_attribute(
        "href", "report.html#reports/miniwob-optimized"
    )
    await page.locator("main summary").click()
    await expect(page.locator("#ax")).to_contain_text("Cancel")
    await expect(page.locator("#outcome")).to_contain_text("奖励 1")
    await expect(page.locator("#totals tr").first).to_contain_text("0 / 6")
    await page.set_viewport_size({"width": 320, "height": 690})
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.close()
    assert not errors


def test_gallery_export_only_packages_reviewed_relatives_and_preserves_ownership(tour, tmp_path):
    import io
    import re
    import zipfile

    gallery = importlib.import_module("build_gallery")
    page = gallery.build()
    assert page == (ROOT / "docs/gallery.html").read_text(encoding="utf-8")
    package = gallery.package(page)
    with zipfile.ZipFile(io.BytesIO(package)) as bundle:
        assert bundle.testzip() is None
        names = {s.removeprefix("WebPilot-Demo/") for s in bundle.namelist()}
        assert b"<body data-demo>" in bundle.read("WebPilot-Demo/reliability.html")
        assert names == {
            "index.html",
            "lookup.html",
            "changes.html",
            "forms.html",
            "field.html",
            "grid.html",
            "reliability.html",
            "gallery.html",
            "brief.html",
            "report.html",
            "receipts.html",
            "summary.html",
            "targets.html",
            "verification.html",
            "examples/click-link.html",
            "examples/confirm-v5.html",
            "examples/status-v5.html",
            "examples/coupon-v4.html",
            "examples/hover-v4.html",
            "examples/interrupted-v4.html",
            "examples/stop-v4.html",
            "examples/subtotal-v4.html",
            "WebPilot.pdf",
            "demos/WebPilot.mp4",
            "MiniWoB-LICENSE.txt",
            "阅读说明.txt",
            *(f"demos/{ep.key}.html" for ep in gallery.published()),
        }
        for name in (
            "index.html",
            "lookup.html",
            "changes.html",
            "forms.html",
            "field.html",
            "grid.html",
            "gallery.html",
            "brief.html",
            "targets.html",
            "verification.html",
        ):
            html = bundle.read("WebPilot-Demo/" + name).decode()
            for href in re.findall(r'<a\b[^>]*\bhref="([^"]+)"', html):
                assert href.split("#")[0] in names
    assert not list(tmp_path.iterdir())


@pytest.mark.browser
async def test_pages_export_keeps_the_download_offline(tour, browser, tmp_path, monkeypatch):
    import gzip
    import zipfile

    gallery = importlib.import_module("build_gallery")
    site = tmp_path / "WebPilot"
    (tmp_path / ".env").write_text("local only", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["build_gallery.py", "--pages", str(site)])
    assert gallery.main() == 0
    with pytest.raises(SystemExit) as existing:
        gallery.main()
    assert existing.value.code == 2
    with zipfile.ZipFile(site / "WebPilot-demo.zip") as archive:
        names = {name.removeprefix("WebPilot-Demo/") for name in archive.namelist()}
        files = {p.relative_to(site).as_posix() for p in site.rglob("*") if p.is_file()}
        frames = {p for p in files if p.startswith("frames/")}
        assert files == names | frames | {"WebPilot-demo.zip", ".nojekyll"}
        assert ".env" not in files
        assert archive.read("WebPilot-Demo/index.html") == BUNDLED.read_bytes()
        for name in names - {"index.html", "reliability.html"}:
            source = archive.read(f"WebPilot-Demo/{name}")
            published = (site / name).read_bytes()
            if b'<script type="application/json" id="record">' in source:
                assert b'type="importmap"' in published and b'type="importmap"' not in source
                assert b"../frames/" not in source
                assert len(gzip.compress(published, 3)) < len(gzip.compress(source, 3)) * 0.60
            else:
                assert published == source
        offline = archive.read("WebPilot-Demo/reliability.html")
        online = (site / "reliability.html").read_bytes()
        assert b"frames/" not in offline.split(b'<script id="evidence"')[1].split(b"</script>")[0]
        assert b"img-src data:;" in offline and b"img-src 'self' data:;" in online
        assert len(gzip.compress(online, 6)) < len(gzip.compress(offline, 6)) // 10

    page = await browser.new_page(offline=True)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    try:
        await page.goto((site / "index.html").as_uri())
        await expect(page.locator("#edition")).to_have_text("交互导览 · 80 秒")
        await expect(page.locator("footer a[download]")).to_have_attribute(
            "href", "WebPilot-demo.zip"
        )
        await expect(page.get_by_role("link", name="GitHub 源码")).to_have_attribute(
            "href", "https://github.com/ddkk0759-ops/WebPilot"
        )
        for width in (320, 390, 768, 1280):
            await page.set_viewport_size({"width": width, "height": 850})
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        await page.locator("#latest").click()
        await page.locator('a[href="examples/confirm-v5.html"]').click()
        await expect(page.locator("#trace")).to_be_visible()
        assert not errors
    finally:
        await page.close()


@pytest.mark.browser
async def test_hosted_report_only_fetches_visible_frames_under_the_project_path(tour, browser):
    from urllib.parse import urlsplit

    report = importlib.import_module("hosted_report")
    source = (ROOT / "docs/reliability.html").read_bytes()
    files = report.hosted_report(source.replace(b"<body>", b"<body data-demo>", 1))
    frames = set(files) - {"reliability.html"}
    page = await browser.new_page(viewport={"width": 390, "height": 820})
    errors = []
    requested = set()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

    async def serve(route):
        url = urlsplit(route.request.url)
        path = url.path.removeprefix("/WebPilot/")
        if url.netloc != "portfolio.test" or path not in files:
            errors.append(route.request.url)
            await route.abort()
            return
        requested.add(path)
        types = {".html": "text/html", ".jpg": "image/jpeg", ".png": "image/png"}
        await route.fulfill(body=files[path], content_type=types[Path(path).suffix])

    await page.route("**/*", serve)
    try:
        root = "https://portfolio.test/WebPilot/reliability.html"
        await page.goto(root + "#writes")
        await expect(page.locator("main h1")).to_be_visible()
        assert requested == {"reliability.html"}
        for key in (
            "pages?study=rows",
            "pages?study=phrasing",
            "pages?study=directory",
            "pages?study=timetable",
            "instructions?group=prices",
            "decisions?study=retry",
            "decisions?study=lookup",
        ):
            await page.evaluate("fragment => {location.hash=fragment}", key)
            await expect(page.locator('nav a[aria-current="page"]')).to_have_attribute(
                "href", "#" + key.split("?")[0]
            )
            param, value = key.split("?")[1].split("=")
            await expect(page.locator(f'main select[data-key="{param}"]').first).to_have_value(
                value
            )
            await expect(page.locator("main img").first).to_be_visible()
            await page.evaluate("Promise.all([...document.images].map(i=>i.decode()))")
            active = await page.locator("main img").evaluate_all(
                "photos => photos.map(img=>img.getAttribute('src'))"
            )
            assert active and set(active) <= frames and set(active) <= requested
        assert 1 < len(requested) < len(frames) // 2
        assert not errors
    finally:
        await page.close()


@pytest.mark.browser
async def test_gallery_preserves_filters_and_opens_the_correct_episode(browser):
    doc = (BUNDLED.parent / "gallery.html").as_uri()
    page = await browser.new_page(offline=True, viewport={"width": 320, "height": 800})
    page.set_default_timeout(5000)
    await page.goto(doc + "#local")
    await expect(page.locator(".card:visible")).to_have_count(1)
    await expect(page.locator(".card:visible")).to_have_attribute("href", "demos/recovery.html")
    await page.locator("[data-filter=image]").press("Enter")
    await expect(page.locator('a[href="demos/color.html"]')).to_be_visible()
    await expect(page.locator('a[href="demos/recovery.html"]')).to_be_hidden()
    await page.locator("[data-filter=replan]").click()
    await expect(page.locator('a[href="demos/booking.html"]')).to_be_visible()
    await page.locator('a[href="demos/booking.html"]').click()
    await expect(page.locator("#trace")).to_be_visible()
    await page.go_back()
    await expect(page.locator("[data-filter=replan]")).to_have_attribute("aria-pressed", "true")
    await page.locator("[data-filter=failed]").click()
    await expect(page.locator(".card:visible")).to_have_count(2)
    for key in ("ax-link", "vision"):
        await expect(page.locator(f'a[href="demos/{key}.html"]')).to_contain_text("未通过")
    await page.locator("[data-filter=all]").click()
    count = await page.locator(".grid a").count()
    assert count == 9
    await expect(page.locator("#count")).to_contain_text(f"{count} 个任务")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.close()


@pytest.mark.browser
async def test_answer_audit_tracks_corrected_verdicts_and_real_receipts(browser):
    page = await browser.new_page(offline=True, viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    page.set_default_timeout(4500)
    doc = (BUNDLED.parent / "verification.html").as_uri()
    await page.goto(doc + "#lantern/changes")
    await expect(page.locator("section tbody tr")).to_have_count(53)
    await expect(page.locator("section tbody tr:visible")).to_have_count(3)
    first = page.locator("tbody tr:visible").first
    await expect(first.locator("mark")).to_have_text("不是")
    await expect(first.locator("td b")).to_have_text(["误收", "误收", "拒绝"])
    await page.locator("summary:visible").click()
    await expect(page.locator(".receipt:visible")).to_contain_text("¥149")
    await page.locator("[data-for=compare]").press("Enter")
    await expect(page).to_have_url(doc + "#compare/changes")
    correct = page.locator("tbody tr:visible").filter(has_text="从较重商品开始叙述")
    await expect(correct.locator("td b")).to_have_text(["误拒", "误拒", "接受"])
    await page.locator("#delta").uncheck()
    await expect(page.locator("tbody tr:visible")).to_have_count(9)
    await page.set_viewport_size({"width": 320, "height": 740})
    await page.reload()
    await expect(page.locator("[data-for=compare]")).to_have_attribute("aria-pressed", "true")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors
    await page.close()


def test_highlights_do_not_treat_answer_text_as_html(tour):
    from html import unescape

    audit = importlib.import_module("verification_view")
    answer = '小计 <a href="abc">&149</a>'
    html = audit.highlights("小计 149", answer)
    assert "<a " not in html and "<mark>" in html
    assert unescape(html.replace("<mark>", "").replace("</mark>", "")) == answer


@pytest.mark.browser
async def test_pair_distribution_drills_down_after_filtering_without_losing_original_indexes(
    browser,
):
    doc = (BUNDLED.parent / "report.html").as_uri()
    page = await browser.new_page(offline=True, viewport={"width": 390, "height": 844})
    route = "#reports/lab-model/pair/lab-model.fusion/lab-model.auto"
    await page.goto(doc + route)
    counts = page.locator('[data-stat="tokens"] td')
    await expect(counts).to_have_text(["23", "0", "1", "-4,210.5"])
    await expect(counts.first.locator("button")).to_have_attribute(
        "title", "Token减少最多的一对，差值 -13,973"
    )
    await page.locator("#common").check()
    await expect(counts.first).to_have_text("17")
    await expect(counts.last).not_to_have_text("-4,210.5")
    await counts.first.locator("button").click()
    await expect(page).to_have_url(doc + route + "/backpack/95")
    await expect(page.locator("#trial-details")).to_be_visible()
    await page.keyboard.press("Escape")
    await page.goto(doc + "#reports/lab-holdout/pair/lab-holdout.fusion/lab-holdout.auto")
    await expect(counts).to_have_text(["24", "0", "0", "-3,963"])
    await expect(page.locator("[data-stat=elapsed] td")).to_have_text(["24", "0", "0", "-18,889"])
    await expect(page.locator("[data-stat=steps] td")).to_have_text(["3", "17", "4", "0"])
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.close()


@pytest.mark.browser
async def test_experiment_choices_are_keyboard_accessible_and_do_not_seek_the_tour(browser):
    page = await browser.new_page(offline=True, viewport={"width": 980, "height": 720})
    errors = []
    page.on("pageerror", lambda problem: errors.append(str(problem)))
    await page.goto(BUNDLED.as_uri())
    await page.locator("#toggle").click()
    latest = page.locator("#latest")
    dialog = page.locator("#experiments")
    await latest.focus()
    await page.keyboard.press("Enter")
    await expect(dialog).to_be_visible()
    await expect(page.locator("#toggle")).to_have_attribute("aria-label", "播放")
    await expect(dialog.locator("button")).to_be_focused()
    value = await page.locator("#seek").input_value()
    await page.keyboard.press("ArrowRight")
    await page.keyboard.press("Tab")
    await expect(dialog.locator("a").first).to_be_focused()
    assert await page.locator("#seek").input_value() == value
    assert await dialog.locator("a").count() == 15
    for index, name in enumerate(["lookup", "changes", "forms", "field", "grid"]):
        await expect(dialog.locator("a").nth(index)).to_have_attribute("href", f"{name}.html")
    await expect(dialog.locator('a[href*="group=fragments"]')).to_have_count(1)
    await expect(dialog.locator('a[href*="study=timetable"]')).to_have_count(1)
    await expect(dialog.locator('a[href*="study=retry"]')).to_have_count(1)
    await expect(dialog.locator('a[href*="study=lookup"]')).to_have_count(1)
    await expect(dialog.locator('a[href="summary.html"]')).to_have_count(1)
    for width, height in ((320, 568), (375, 800), (720, 390), (1280, 800)):
        await page.set_viewport_size({"width": width, "height": height})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert await dialog.evaluate("el => el.scrollWidth <= el.clientWidth")
        await dialog.locator("a").last.scroll_into_view_if_needed()
        await expect(dialog.locator("a").last).to_be_in_viewport()
    await page.keyboard.press("Escape")
    await expect(latest).to_be_focused()
    await expect(dialog).not_to_be_visible()
    assert await page.locator("#seek").input_value() == value
    await page.keyboard.press("ArrowRight")
    assert await page.locator("#seek").input_value() != value
    assert not errors
    await page.close()


@pytest.mark.browser
async def test_paired_receipts_open_offline_and_stay_navigable_on_small_screens(browser):
    page = await browser.new_page(offline=True, viewport={"width": 1280, "height": 840})
    errors = []
    page.on("pageerror", lambda problem: errors.append(str(problem)))
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    await page.goto(BUNDLED.as_uri())
    await page.locator("#latest").click()
    await page.locator('#experiments a[href^="receipts.html"]').click()
    await expect(page.locator("#pair-summary")).to_contain_text("24 对样本")
    await expect(page.locator("#receipt-diff")).to_contain_text("前序操作相同")
    await expect(page.locator("#paired-table")).to_contain_text("本机整理次数")
    await expect(page.locator("#paired-table")).to_contain_text("模型调用总数")
    await page.locator("#receipt-diff button").first.click()
    await expect(page.locator("#trial-details")).to_contain_text("本机整理")
    await expect(page.locator("#trial-details")).to_contain_text("本步调用 0 次")
    pair = page.url
    parent = pair.rsplit("/", 2)[0]
    # The fragment must already point back to the pair after the next microtask.
    # Waiting for the native dialog close event instead loses immediate reopenings.
    closed = await page.locator("#modal").evaluate(
        "async el => { el.close(); await Promise.resolve(); return location.href }"
    )
    assert closed == parent
    await page.locator("#common").check()
    await expect(page.locator("#receipt-diff")).to_be_visible()
    for width in (320, 360, 720):
        await page.set_viewport_size({"width": width, "height": 720})
        await page.goto(pair)
        await expect(page.locator("#modal")).to_be_visible()
        await page.locator("#modal [data-trial='1']").click()
        await expect(page.locator("#trial-details")).to_contain_text("本机整理")
        assert await page.locator("#modal").evaluate("el => el.scrollWidth <= el.clientWidth")
        await page.keyboard.press("Escape")
        assert await page.evaluate("location.href") == parent
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.reload()
    await expect(page.locator("#receipt-diff")).to_be_visible()
    await expect(page.locator("#modal")).not_to_be_visible()
    await page.goto((BUNDLED.parent / "receipts.html").as_uri())
    await expect(page.locator("#receipt-diff")).to_be_visible()
    await page.goto(BUNDLED.as_uri())
    await page.locator("#latest").click()
    await page.locator('#experiments a[href$="status-v5.html"]').click()
    await expect(page.locator("#outcome")).to_contain_text("派送中")
    await expect(page.locator("#outcome")).to_contain_text("本步未调用模型")
    await expect(page.locator(".trace-step").last).to_contain_text("本机整理")
    await page.locator(".trace-step").last.click()
    await expect(page.get_by_text("回答来源", exact=True)).to_be_visible()
    assert not errors
    await page.close()


@pytest.mark.browser
async def test_hosted_replays_select_the_exact_recorded_frame_on_every_step(tour, browser):
    import json

    hosted = importlib.import_module("hosted_replay")
    docs = BUNDLED.parent
    paths = [*docs.glob("demos/*.html"), *docs.glob("examples/*.html")]
    paths.extend((docs / "receipts.html", docs / "report.html"))
    files = {path.relative_to(docs).as_posix(): path.read_bytes() for path in paths}
    hosted.hosted_replays(files)
    root = "https://portfolio.test/WebPilot/"
    page = await browser.new_page()
    errors = []
    seen = set()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

    async def serve(route):
        url = route.request.url
        path = url.removeprefix(root)
        if not url.startswith(root) or path not in files:
            errors.append(url)
            await route.abort()
            return
        if path.endswith(".jpg"):
            seen.add(path)
        content_type = "image/jpeg" if path.endswith(".jpg") else "text/html; charset=utf-8"
        await route.fulfill(body=files[path], content_type=content_type)

    await page.route("**/*", serve)
    try:
        for path in paths:
            name = path.relative_to(docs).as_posix()
            data = json.loads(files[name].partition(hosted.RECORD)[2].partition(b"</script>")[0])
            seen.clear()
            await page.goto(root + name)
            link = page.get_by_role("link", name="返回 WebPilot 在线导览")
            assert await link.evaluate("a => a.href") == root
            if "steps" not in data:
                await expect(page.locator("main")).to_contain_text("评测报告")
                assert not seen
                continue
            await expect(page.locator("#trace")).to_be_visible()
            first = data["steps"][0]["frame"].removeprefix("../")
            await page.evaluate("Promise.all([...document.images].map(i => i.decode()))")
            assert seen == {first}
            for step in data["steps"]:
                await page.locator(f"#trace [data-index='{step['index']}']").click()
                frame = page.locator('main img[src^="../frames/"]')
                await expect(frame).to_have_attribute("src", step["frame"])
                await frame.evaluate("img => img.decode()")
            assert seen == {step["frame"].removeprefix("../") for step in data["steps"]}
        assert not errors
    finally:
        await page.close()


def test_packaging_reports_all_outdated_embedded_pages_without_overwriting(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    check = importlib.import_module("check_showcase")
    monkeypatch.setattr(
        check,
        "BUILDERS",
        {
            "field.html": lambda: "new",
            "forms.html": lambda: "current",
            "index.html": lambda: "fresh",
        },
    )
    with pytest.raises(ValueError, match=r"field\.html、index\.html") as error:
        check.verify({"field.html": b"stale", "forms.html": b"current"})
    assert "forms.html" not in str(error.value)
    target = tmp_path / "review"
    check.verify(out=target)
    assert (target / "field.html").read_bytes() == b"new"
    (target / "field.html").write_bytes(b"my edits")
    with pytest.raises(FileExistsError):
        check.verify(out=target)
    assert (target / "field.html").read_bytes() == b"my edits"
