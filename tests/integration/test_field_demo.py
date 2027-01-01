"""Exercise the same visible table reader in the portable V6 demonstration."""

import importlib
from pathlib import Path

import pytest
from playwright.async_api import expect

from webpilot.web.reliability import script_hash

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "docs" / "field.html"


def test_exercise_uses_archived_counts_and_exact_live_reader_code(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    demo = importlib.import_module("build_field_demo")
    text = DEMO.read_text("utf-8")
    assert text == demo.build() and "%%" not in text
    script = text.rpartition("<script>")[2].partition("</script>")[0]
    assert "script-src '" + script_hash(script.encode()) + "'" in text
    assert "connect-src 'none'" in text
    for filename in ("collect.js", "field.js"):
        assert (ROOT / "src/webpilot/browser" / filename).read_text("utf-8") in script
    assert "72 个预设回答" in text and "12 个能在页面上找到" in text
    assert "112 个条件匹配案例" in text


@pytest.mark.browser
async def test_an_offline_visitor_can_try_each_scenario_and_change_the_candidate(browser):
    page = await browser.new_page(offline=True)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console", lambda message: errors.append(message.text) if message.type == "error" else None
    )
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    try:
        text = page.locator("#text-result")
        field = page.locator("#field-result")
        details = page.locator("#verdict")
        await page.goto((ROOT / "docs/index.html").as_uri())
        await page.locator("#latest").click()
        await page.locator("#experiments a[href='field.html']").click()
        await expect(field).to_have_text("拒绝")
        await expect(text).to_have_text("找到")
        await expect(details).to_contain_text("21:40 属于南门")
        for width, height in [(320, 568), (390, 844), (720, 390), (768, 768), (1280, 800)]:
            await page.set_viewport_size({"width": width, "height": height})
            await page.goto(DEMO.as_uri())
            await page.reload()
            await expect(field).to_have_text("拒绝")
            assert await page.locator("table").evaluate(
                "t => t.getBoundingClientRect().bottom <= innerHeight"
            )
            for variant, result in (
                ("swap", "通过"),
                ("repeat", "未核验"),
                ("update", "未核验"),
                ("columns", "拒绝"),
                ("original", "拒绝"),
            ):
                button = page.locator(f'[data-scene="{variant}"]')
                await button.click()
                await expect(button).to_have_attribute("aria-pressed", "true")
                await expect(text).to_have_text("找到")
                await expect(field).to_have_text(result)
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                if variant == "update":
                    await expect(details).to_contain_text("两次读到的时间不同")
                if variant == "repeat":
                    await expect(details).to_contain_text("两个站点都叫西门")
                if variant == "columns":
                    await page.get_by_role("button", name="22:10").click()
                    await expect(field).to_have_text("通过")
                    await expect(details).to_contain_text("第 3 行、第 1 列")
                    await page.get_by_role("button", name="21:40").click()
            await page.get_by_role("button", name="23:30").click()
            await expect(text).to_have_text("未找到")
            await expect(field).to_have_text("拒绝")
        await page.goto(DEMO.as_uri() + "#swap")
        await page.reload()
        await expect(field).to_have_text("通过")
        await page.locator("summary").click()
        await expect(page.locator("details code")).to_contain_text("--where")
        await page.locator(".tour").click()
        await expect(page.locator("#latest")).to_be_visible()
        assert not errors
    finally:
        await page.close()


@pytest.mark.browser
async def test_live_visibility_recheck_does_not_trust_a_precomputed_label(browser):
    page = await browser.new_page(offline=True)
    try:
        await page.goto(DEMO.as_uri())
        style = await page.add_style_tag(content="table td.sought{opacity:0}")
        await page.get_by_role("button", name="22:10").click()
        await expect(page.locator("#field-result")).to_have_text("未核验")
        await style.evaluate("node => node.remove()")
        await page.locator("#refocus").click()
        await expect(page.locator("#field-result")).to_have_text("通过")
        await page.evaluate("() => { Element.prototype.checkVisibility = undefined; }")
        await page.get_by_role("button", name="21:40").click()
        await expect(page.locator("#field-result")).to_have_text("未核验")
        await expect(page.locator("#verdict")).to_contain_text("浏览器不支持")
    finally:
        await page.close()


@pytest.mark.browser
async def test_resolve_duplicate_names_with_the_actual_second_condition(browser):
    page = await browser.new_page(offline=True)
    try:
        for width, height in ((1366, 800), (390, 844), (720, 390), (320, 568)):
            await page.set_viewport_size({"width": width, "height": height})
            await page.goto(DEMO.as_uri())
            await page.reload()
            await expect(page.locator("#clarify")).to_be_hidden()
            await page.locator('[data-scene="repeat"]').click()
            await expect(page.locator("#clarify")).to_be_visible()
            await expect(page.locator("#multi-report")).to_be_visible()
            await expect(page.locator("#single-report")).to_be_hidden()
            assert await page.locator("#multi-report b").all_text_contents() == [
                "40",
                "16",
                "16",
                "40",
            ]
            await expect(page.locator("#verdict p")).to_contain_text("方向能区分")
            for direction, outcome, highlight in (
                ("返程", "通过", "21:40"),
                ("去程", "拒绝", "22:10"),
                ("", "未核验", None),
                ("去程", "拒绝", "22:10"),
            ):
                button = page.locator(f'[data-direction="{direction}"]')
                await button.click()
                await expect(button).to_have_attribute("aria-pressed", "true")
                await expect(page.locator("#field-result")).to_have_text(outcome)
                if highlight:
                    await expect(page.locator("td.sought")).to_have_text(highlight)
                    await expect(page.locator("#options")).to_contain_text(
                        f"--where '方向={direction}'"
                    )
                else:
                    await expect(page.locator("td.sought")).to_have_count(2)
                    await expect(page.locator("#options")).not_to_contain_text("方向=")
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            await page.get_by_role("button", name="22:10").click()
            await expect(page.locator("#verdict h3")).to_contain_text("去程")
            await page.locator('[data-scene="original"]').click()
            await expect(page.locator("#clarify")).to_be_hidden()
            await expect(page.locator("#options")).not_to_contain_text("方向=")
    finally:
        await page.close()
