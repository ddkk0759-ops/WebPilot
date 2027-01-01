"""Exercise the same evidence page offline, including deep links and real traces."""

import importlib
import io
import json
import re
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
from playwright.async_api import expect

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "docs/reliability.html"
TABS = ("writes", "limits", "instructions", "pages", "memory", "answers", "decisions", "cost")
pytestmark = pytest.mark.browser


@pytest_asyncio.fixture
async def report_page(browser):
    page = await browser.new_page(offline=True)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.set_default_timeout(5000)
    try:
        yield page
    finally:
        await page.close()
    assert not errors


async def visit(page, route):
    await page.goto(FILE.as_uri() + "#" + route)
    tab = route.split("?")[0]
    await expect(page.locator('nav a[aria-current="page"]')).to_have_attribute("href", "#" + tab)
    await expect(page.locator("h1")).to_be_visible()


async def test_all_views_are_portable_and_fit_small_screens(report_page):
    page = report_page
    for tab in TABS:
        await visit(page, tab)
        await page.evaluate("Promise.all([...document.images].map(i => i.decode()))")
        assert not re.search(
            r"\b(?:undefined|NaN|null|Infinity)\b", await page.locator("main").inner_text()
        )
        for href in await page.locator("a").evaluate_all(
            "items => items.map(a => a.getAttribute('href'))"
        ):
            link = urlsplit(href)
            assert not link.scheme and not link.netloc
            if link.path:
                path = (FILE.parent / link.path).resolve()
                assert path.is_file() and path.is_relative_to(ROOT), path
            else:
                assert link.fragment.split("?")[0] in {*TABS, "top", "main"}
        for width in (320, 390, 720, 1024, 1360):
            await page.set_viewport_size({"width": width, "height": 900})
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                tab,
                width,
            )
            if width == 320:
                clipped = await page.locator("main select").evaluate_all(
                    """items => items.filter(select => {
                      const style = getComputedStyle(select);
                      const measure = document.createElement('canvas').getContext('2d');
                      measure.font = style.font;
                      const width = select.clientWidth -
                          parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
                      return [...select.options].some(option =>
                          measure.measureText(option.textContent).width > width + 2);
                    }).map(select => select.dataset.key)"""
                )
                assert not clipped, (tab, clipped)
        assert await page.locator("select").count() >= 2


async def test_portable_demo_only_links_to_included_files(report_page, tmp_path, monkeypatch):
    """Source-only links can also be created dynamically after changing a filter."""
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    gallery = importlib.import_module("build_gallery")
    demo = tmp_path / "WebPilot-Demo"
    with zipfile.ZipFile(io.BytesIO(gallery.package(gallery.build()))) as archive:
        archive.extractall(tmp_path)
    page = report_page
    routes = [
        *TABS,
        "pages?policy=guard&variant=absent",
        "pages?policy=guidance&variant=absent",
        "pages?policy=answer&variant=absent",
        "pages?study=rows",
        "pages?study=phrasing",
        "pages?study=directory",
        "pages?study=directory&change=clock&state=open",
        "pages?study=transfer",
        "pages?study=transfer&pair=named",
        "pages?study=timetable",
        "pages?study=timetable&pair=both&layout=columns&sample=1-0",
        "instructions?group=intent&case=code_help",
        "instructions?group=fragments&case=past_coupon",
        "instructions?group=prices",
        "instructions?group=prices&case=pack&pair=compare",
        "memory?study=fields&state=current",
        "memory?study=guidance&seed=6151",
        "cost?study=mini",
        "decisions?contrast=BD",
        "decisions?study=retry",
        "decisions?study=retry&vary=picture&fixed=feedback_object",
        "decisions?study=lookup&start=live&sample=terms-2-2",
        "decisions?study=lookup&start=inject&pair=field&sample=terms-2-2",
    ]
    found = set()
    for route in routes:
        await page.goto((demo / "reliability.html").as_uri() + "#" + route)
        await expect(page.locator("nav [aria-current]")).to_have_attribute(
            "href", "#" + route.split("?")[0]
        )
        await expect(page.locator("main h1")).to_be_visible()
        for href in await page.locator("a[href]").evaluate_all(
            "links => links.map(a => a.getAttribute('href'))"
        ):
            target = urlsplit(href)
            assert not target.scheme and not target.netloc
            if target.path:
                path = (demo / target.path).resolve()
                assert path.is_relative_to(demo.resolve()) and path.is_file(), href
                found.add(target.path)
    assert {f"examples/{case}-v4.html" for case in ("coupon", "interrupted", "hover")} <= found


async def test_paired_writes_and_deep_link_changes(report_page):
    page = report_page
    await visit(page, "writes")
    control = page.locator("article.control")
    guarded = page.locator("article.guarded")
    await expect(control.locator(".quantity")).to_have_count(4)
    assert await control.locator(".quantity").all_text_contents() == ["0件", "2件", "4件", "2件"]
    await expect(control).to_contain_text("实际写入 3 次")
    await expect(guarded).to_contain_text("实际写入 1 次")
    for card in (control, guarded):
        await card.locator("summary").click()
        await expect(card.locator("li.fault")).to_be_visible()
    await page.locator('[data-key="condition"]').select_option("normal")
    await expect(control).to_contain_text("全程没有注入中断")
    await expect(control.locator("details[open]")).to_have_count(1)
    await expect(guarded.locator("li.fault")).to_have_count(0)
    await page.locator('[data-key="case"]').select_option("booking")
    await page.wait_for_url(re.compile("case=booking"))
    await page.reload()
    await expect(page.locator('[data-key="case"]')).to_have_value("booking")
    await page.go_back()
    await expect(page.locator('[data-key="case"]')).to_have_value("backpack")
    await page.locator('[data-key="rcase"]').select_option("lantern")
    await expect(page.locator("table").last).to_contain_text("加购写入")
    await expect(page.locator("table").last.locator("tbody tr")).to_have_count(6)


async def test_limits_distinguish_model_calls_from_browser_replay(report_page):
    page = report_page
    await visit(page, "limits?policy=model&task=cheapest&seed=4211&arm=blocked")
    pair = page.locator(".replay-pair")
    await expect(pair).to_contain_text("原模型 · 11 步")
    await expect(pair).to_contain_text("4 次拦截")
    await expect(pair).to_contain_text("10 次模型调用")
    await expect(pair).to_contain_text("第 2 步提前停止")
    await expect(pair).to_contain_text("实际写入")
    await expect(pair.locator(".guarded")).to_contain_text("停止有依据")
    await expect(pair.locator(".guarded")).to_contain_text("319 元")
    for toggle in await pair.locator("summary").all():
        await toggle.click()
    await expect(pair.locator("li")).to_have_count(11)
    await expect(pair.locator("li.fault")).to_have_count(4)
    await expect(pair.get_by_text("重放结果一致", exact=True)).to_have_count(1)
    await expect(pair.get_by_text("仅在原轨迹中出现")).to_have_count(10)
    await expect(pair.locator("pre")).to_contain_text("319")
    await page.set_viewport_size({"width": 320, "height": 680})
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    arm = page.locator('[data-key="arm"]')
    await arm.select_option("feasible")
    await expect(pair).to_contain_text("没有提前停止")
    await expect(pair.locator(".guarded")).to_contain_text("任务通过")
    await expect(pair.locator("li")).to_have_count(7)
    await expect(pair.locator("pre")).to_have_count(0)
    await arm.select_option("no_hint")
    await expect(pair).to_contain_text("原模型 · 10 步")
    await page.locator('[data-key="policy"]').select_option("local")
    await expect(pair).to_have_count(0)
    await expect(arm).to_have_count(0)


async def test_model_and_probe_views_have_separate_sources(report_page):
    page = report_page
    await visit(page, "pages?variant=listener&policy=model")
    await expect(page.locator(".witness img")).to_have_count(2)
    await page.evaluate("Promise.all([...document.images].map(i => i.decode()))")
    await expect(page.locator(".guarded .target-box")).to_have_count(1)
    await page.locator('[data-key="policy"]').select_option("probe")
    await expect(page.locator(".eyebrow")).to_contain_text("固定脚本")
    await expect(page.locator(".witness")).to_have_count(0)
    await page.locator('[data-key="variant"]').select_option("absent")
    await expect(page.locator("main")).to_contain_text("未误编号")
    await visit(page, "limits?policy=local&task=total")
    await expect(page.locator("main")).to_contain_text("停止有依据")
    await page.locator('[data-key="policy"]').select_option("model")
    await expect(page.locator(".eyebrow")).to_contain_text("Qwen")
    await visit(page, "instructions?case=sum")
    await expect(page.locator(".limited")).to_contain_text("单价上限 250 元")
    await expect(page.locator(".limited")).to_contain_text("合计上限 250 元")
    await expect(page.locator(".limited .permission-result").last).to_contain_text("写入 0 次")
    await expect(page.locator(".allowed .permission-result").last).to_contain_text("写入 1 次")
    await visit(page, "memory?task=expired")
    await expect(page.locator(".goal")).to_contain_text("重新确认")
    await expect(page.locator(".compare pre")).to_have_count(2)
    await visit(page, "answers?filter=missed&split=transfer")
    await expect(page.locator(".guarded")).to_contain_text("V4 初测 · 认可")
    await page.locator('[data-key="split"]').select_option("development")
    await expect(page.locator(".subtitle")).to_contain_text("105 条")
    await visit(page, "decisions?contrast=AC")
    await expect(page.locator(".compare article")).to_have_count(2)
    await page.locator('[data-key="contrast"]').select_option("BD")
    await expect(page.locator(".compare article").last).to_contain_text("JSON Schema ＋ 复用导航")
    await expect(page.locator("table").first.locator("tbody tr")).to_have_count(4)
    await visit(page, "cost?task=coupon")
    await expect(page.locator('select[data-key="seed"] option')).to_have_count(5)
    await expect(page.locator("main")).to_contain_text("BrowserGym")


async def test_single_retry_keeps_the_same_question_and_only_changes_one_setting(report_page):
    page = report_page
    await visit(page, "decisions")
    await page.locator('[data-key="study"]').select_option("retry")
    await expect(page.locator("h1")).to_contain_text("下一步能答对吗")
    await expect(page.locator(".metric b")).to_have_text(["13 → 20", "11 → 17", "8 → 11"])
    await expect(page.locator("tbody tr")).to_have_count(12)
    await expect(page.locator('[data-key="sample"] option')).to_have_count(23)
    sample = "directory-v5/gallery-0-open-explicit"
    await page.locator('[data-key="sample"]').select_option(sample)
    await expect(page.locator(".goal")).to_contain_text("木器展厅")
    await page.locator('[data-key="vary"]').select_option("picture")
    await expect(page.locator("[data-retry=retry_object_text]")).to_contain_text("格式无效")
    await expect(page.locator("[data-retry=retry_object_image]")).to_contain_text("符合原题")
    await expect(page.locator(".witness")).to_contain_text("仅右侧")
    await page.locator(".open-frame").click()
    await expect(page.locator("dialog[open]")).to_be_visible()
    await page.keyboard.press("Escape")
    await page.locator(".baseline summary").first.click()
    await expect(page.locator(".baseline pre").first).to_contain_text('"tool":"text"')
    await page.locator('[data-key="vary"]').select_option("hint")
    await expect(page.locator("[data-retry=feedback_object_image]")).to_be_visible()
    await expect(page.locator('[data-key="sample"]')).to_have_value(sample)
    await expect(page.locator(".baseline pre").first).to_be_visible()
    await page.locator(".guarded summary").last.click()
    await expect(page.locator(".guarded pre").last).to_contain_text("上一步格式无效")
    await expect(page.locator(".baseline pre").last).not_to_contain_text("上一步格式无效")
    await page.locator('[data-key="vary"]').select_option("example")
    await page.locator('[data-key="fixed"]').select_option("object_text")
    await expect(page.locator("[data-retry=example_object_text]")).to_be_visible()
    await expect(page.locator(".guarded pre").last).to_contain_text('"value":"原文"')
    await expect(page.locator(".witness")).to_contain_text("两侧都只收到文字")
    await expect(page.locator(".guarded pre").last).not_to_contain_text("蓝底白字")
    for width in (320, 390, 765, 1024, 1440):
        await page.set_viewport_size({"width": width, "height": 800})
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    await page.locator('[data-key="study"]').select_option("full")
    await expect(page.locator("h1")).to_contain_text("格式正确")
    assert "sample=" not in page.url


async def test_field_comparison_separates_an_injected_error_from_live_model_calls(report_page):
    page = report_page
    await visit(page, "decisions?study=lookup&start=inject&pair=hint&sample=terms-2-2")
    await expect(page.locator(".metric b")).to_have_text(["8 → 16", "6 → 16", "58 → 40"])
    await expect(page.locator(".goal")).to_contain_text("红枫驿站的自助机")
    await expect(page.locator(".retry-evidence")).to_contain_text("B 区")
    await expect(page.locator("tbody tr")).to_have_count(4)
    await expect(page.locator('[data-key="sample"] option')).to_have_count(24)
    await expect(page.locator(".guarded .kv")).to_contain_text("自助机")
    await page.locator(".guarded > details > summary").click()
    await expect(page.locator(".guarded .steps li").first).to_contain_text("没有调用模型")
    await expect(page.locator(".guarded .steps li").first.locator("details")).to_have_count(0)
    await page.locator(".guarded .steps summary").first.click()
    await expect(page.locator(".guarded .steps pre").first).to_contain_text("上一步格式无效")
    await page.locator('[data-key="pair"]').select_option("both")
    await expect(page.locator("[data-card=position]")).to_be_visible()
    await expect(page.locator(".guarded .steps pre").first).to_contain_text('"字段值": "B 区"')
    await page.locator('[data-key="start"]').select_option("live")
    await expect(page.locator('[data-card="live-position"]')).to_be_visible()
    await expect(page.locator(".guarded a")).to_have_attribute(
        "href", "../reports/lookup-v5/live-position/terms-2-2.zip"
    )
    await expect(page.locator(".guarded .steps")).not_to_contain_text("注入无效动作")
    await expect(page.locator(".guarded .steps pre").first).not_to_contain_text("上一步格式无效")
    await expect(page.locator('[data-key="sample"]')).to_have_value("terms-2-2")
    await page.locator('[data-key="sample"]').select_option("terms-2-0")
    await expect(page.locator(".goal")).to_contain_text("咨询柜台")
    await expect(page.locator(".retry-evidence")).to_contain_text("一楼西侧")
    for width in (320, 390, 768, 1024):
        await page.set_viewport_size({"width": width, "height": 760})
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    await page.locator('[data-key="study"]').select_option("retry")
    await expect(page.locator("h1")).to_contain_text("下一步能答对吗")
    assert "start=" not in page.url and "sample=" not in page.url


async def test_format_comparison_keeps_the_incomplete_call_and_timeout(report_page):
    page = report_page
    await visit(page, "decisions?contrast=AC&task=color&seed=1237")
    control, schema = await page.locator(".compare .arm").all()
    await expect(control).to_contain_text("超时 · 未通过")
    await expect(control).to_contain_text("3 次调用")
    await expect(control).to_contain_text("有 1 次调用已计入用量")
    await expect(control.locator(".steps li")).to_have_count(2)
    await expect(schema).to_contain_text("已验收的回答")
    await page.locator('[data-key="contrast"]').select_option("BD")
    await expect(control).to_contain_text("已验收的回答")
    await expect(control).not_to_contain_text("超时 · 未通过")
    await expect(page.locator('[data-key="task"]')).to_have_value("color")
    await expect(page.locator('[data-key="seed"]')).to_have_value("1237")
    await visit(page, "decisions?contrast=BD&task=backpack&seed=1277")
    await expect(control).to_contain_text("未核实")
    await expect(control).to_contain_text("砾石徒步包")
    await expect(control).to_contain_text("无法把金额明确对应到小计")
    await expect(page.locator("main")).to_contain_text("两边都通过的 10 对")


async def test_library_retest_discloses_the_changed_context_and_uses_matching_traces(report_page):
    page = report_page
    await visit(page, "pages")
    await page.get_by_role("link", name="核对未收录复测 →").click()
    await expect(page.locator('[data-key="policy"]')).to_have_value("rows")
    await expect(page.locator('[data-key="variant"]')).to_have_value("absent")
    await expect(page.locator("main")).to_contain_text("同样的 36 道题")
    for toggle in await page.get_by_text("查看第一步的文字输入").all():
        await toggle.click()
    contexts = page.locator("details[open] pre")
    await expect(contexts).to_have_count(2)
    await expect(contexts.first).not_to_contain_text("所在行原文")
    await expect(contexts.last).to_contain_text("所在行原文")
    links = page.locator('.compare a[href$=".zip"]')
    left, right = [await link.get_attribute("href") for link in await links.all()]
    assert left.startswith("../reports/reveal-v4-model/absent-")
    assert right == left.replace("reveal-v4-model", "reveal-v4-rows")
    assert all((FILE.parent / link).is_file() for link in (left, right))
    await page.get_by_role("link", name="回到 V3 与 V4 的对照 →").click()
    await expect(page.locator('[data-key="policy"]')).to_have_value("model")
    await expect(page.locator('[data-key="variant"]')).to_have_value("absent")
    await expect(links.last).to_have_attribute("href", left)


async def test_one_proposal_view_preserves_the_screen_while_switching_the_goal(report_page):
    page = report_page
    await visit(page, "pages?study=rows&scene=route-0-0&target=unavailable")
    panel = page.locator(".row-preview")
    await expect(panel).to_contain_text("东湖线")
    await expect(panel).to_contain_text("只回答“暂停运营”")
    await expect(page.locator(".control")).to_contain_text("会拦截")
    review = page.locator("section.sheet").filter(has_text="执行前检查能拦住")
    rows = review.locator("tbody tr")
    await expect(rows.first.locator("td")).to_have_text(["选中其他行", "14", "14", "0", "0"])
    await expect(rows.nth(1).locator("td")).to_have_text(["原提议正确", "16", "0", "16", "0"])
    await expect(rows.last.locator("td")).to_have_text(["没有有效提议", "2", "0", "0", "2"])
    picture = panel.locator("img")
    await picture.evaluate("img => img.decode()")
    seen = await picture.get_attribute("src")
    assert seen.startswith("data:image/jpeg")
    await panel.locator(".link").click()
    await expect(panel).to_contain_text("点击 [1] 青石线")
    await expect(page.locator(".control")).to_contain_text("允许执行")
    assert seen == await picture.get_attribute("src")
    await page.locator('[data-key="scene"]').select_option("route-0-1")
    await expect(panel).to_contain_text("点击 [2] 青石线")
    assert seen != await picture.get_attribute("src")
    await page.locator(".guarded summary").click()
    await expect(page.locator(".guarded pre")).to_contain_text("未匹配到编号")
    await expect(page.locator(".control pre")).not_to_contain_text("未匹配到编号")
    for size in (320, 1024):
        await page.set_viewport_size({"width": size, "height": 820})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator('[data-key="study"]').select_option("library")
    await expect(page.locator("h1")).to_contain_text("查看馆藏")
    await expect(page.locator(".witness img")).to_have_count(2)
    assert "target=" not in page.url


async def test_quoted_query_and_real_lookup_expose_the_original_evidence(report_page):
    page = report_page
    await visit(page, "pages?study=phrasing")
    await expect(page.locator(".control .kv")).to_contain_text("点击 · [1]")
    await expect(page.locator(".guarded .kv")).to_contain_text("回答 · 临时闭馆")
    original = await page.locator(".row-preview img").get_attribute("src")
    await page.locator(".row-preview .link").click()
    await expect(page.locator(".row-preview h3")).to_contain_text("如果")
    assert await page.locator(".row-preview img").get_attribute("src") == original
    await expect(page.locator(".control .kv")).to_contain_text("回答 · 临时闭馆")
    await page.locator('[data-key="study"]').select_option("directory")
    await expect(page.locator(".control")).to_contain_text("进过其他地点")
    await expect(page.locator(".guarded")).to_contain_text("没有进错地点")
    await expect(page.locator(".guarded")).to_contain_text("布展中")
    link = page.locator(".guarded .meta a")
    await expect(link).to_have_attribute(
        "href", "../reports/directory-v5/time/gallery-0-closed-spoken.zip"
    )
    await page.locator('[data-key="change"]').select_option("clock")
    await page.locator('[data-key="state"]').select_option("open")
    await expect(page.locator(".guarded .callout")).to_contain_text("09:25")
    await expect(page.locator(".control")).to_contain_text("按需发图")
    await expect(page.locator(".guarded")).to_contain_text("核对时间")
    await page.locator('[data-role="lookup-arrival-guarded"] summary').click()
    await expect(page.locator('[data-role="lookup-arrival-guarded"] pre')).to_contain_text(
        "保留数字与冒号"
    )
    await page.locator('[data-key="shift"]').select_option("1")
    await page.locator('[data-key="category"]').select_option("service")
    await expect(link).to_have_attribute(
        "href", "../reports/directory-v5/time/service-1-open-spoken.zip"
    )
    await page.locator('[data-role="lookup-steps-guarded"] summary').click()
    await expect(page.locator(".guarded .steps li")).to_have_count(2)
    await page.evaluate("Promise.all([...document.images].map(i => i.decode()))")
    for width in (320, 768, 1200):
        await page.set_viewport_size({"width": width, "height": 800})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator('[data-key="study"]').select_option("library")
    await expect(page.locator("h1")).to_contain_text("查看馆藏")
    assert "change=" not in page.url and "category=" not in page.url


async def test_weekdays_keep_the_same_question_in_three_layouts_and_expose_regressions(report_page):
    page = report_page
    await visit(page, "pages?study=timetable&layout=blocks&sample=0-2")
    await expect(page.locator("h1")).to_contain_text("时刻表")
    await expect(page.locator(".control .callout")).to_contain_text("未提交回答")
    await expect(page.locator(".guarded .callout")).to_contain_text("09:35")
    await expect(page.locator(".metrics")).to_contain_text("22 → 24")
    await expect(page.locator(".metrics")).to_contain_text("63 → 48")
    await expect(page.locator(".guarded a")).to_have_attribute(
        "href", "../reports/timetable-v5/weekday/blocks-0-2.zip"
    )
    await page.locator('[data-role="schedule-detail-guarded"] summary').click()
    await expect(page.locator('[data-role="schedule-detail-guarded"] pre')).to_contain_text(
        "日期“周日”、项目“开馆时间”和时刻“09:35”"
    )
    await page.locator('[data-role="schedule-steps-control"] summary').click()
    await expect(page.locator(".control .steps li")).to_have_count(5)
    goal = page.locator('[data-schedule="goal"]')
    question = await goal.inner_text()
    await page.locator('[data-key="pair"]').select_option("link")
    await expect(page.locator(".guarded .callout")).to_contain_text("未提交回答")
    await expect(page.locator(".metrics")).to_contain_text("24 → 22")
    for layout in ("columns", "rows", "blocks"):
        await page.locator('[data-key="layout"]').select_option(layout)
        await expect(page.locator(".guarded a")).to_have_attribute(
            "href", f"../reports/timetable-v5/emphasis/{layout}-0-2.zip"
        )
        assert await goal.inner_text() == question
        await page.evaluate("Promise.all([...document.images].map(image => image.decode()))")
    await page.locator('[data-key="sample"]').select_option("1-3")
    await page.locator('[data-key="pair"]').select_option("both")
    await expect(page.locator(".metrics")).to_contain_text("55 → 48")
    await page.reload()
    await expect(goal).to_contain_text("白石公园线 · 周二 · 首班时间 · 06:20")
    await expect(page.locator(".guarded .callout")).to_contain_text("06:20")
    for width in (320, 390, 768, 1200):
        await page.set_viewport_size({"width": width, "height": 800})
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    await page.locator('[data-key="study"]').select_option("transfer")
    await expect(page.locator("h1")).to_contain_text("换一批网页")
    assert "layout=" not in page.url and "sample=" not in page.url


async def test_new_pages_distinguish_literal_values_wrong_navigation_and_grading(report_page):
    page = report_page
    await visit(page, "pages?study=transfer")
    await expect(page.locator("h1")).to_contain_text("换一批网页")
    await expect(page.locator(".control .callout")).to_contain_text("没有提交回答")
    await expect(page.locator(".guarded .callout")).to_contain_text("检修中")
    await expect(page.locator(".guarded .callout")).to_contain_text("首次作答通过")
    await page.get_by_role("link", name=re.compile("含正确时间")).click()
    await expect(page.locator(".control .callout")).to_contain_text("18:00")
    await expect(page.locator(".control")).to_contain_text("未通过")
    await page.get_by_role("link", name=re.compile("西岸花市")).click()
    await expect(page.locator(".control")).to_contain_text("进过其他地点")
    await expect(page.locator(".guarded")).to_contain_text("首次作答通过")
    await expect(page.locator(".guarded .meta a")).to_have_attribute(
        "href", "../reports/transfer-v5/terms/prefix-1-0.zip"
    )
    await page.locator('[data-key="category"]').select_option("disabled")
    await expect(page.locator('[data-key="sample"] option')).to_have_count(4)
    assert "sample=" not in page.url
    await page.locator('[data-key="sample"]').select_option("disabled-1-1")
    await page.reload()
    await expect(page.locator('[data-key="sample"]')).to_have_value("disabled-1-1")
    await expect(page.locator(".guarded")).to_contain_text("通过核验")


async def test_zoomed_original_frames_work_with_keyboard_and_without_network(report_page):
    page = report_page
    await page.set_viewport_size({"width": 320, "height": 690})
    await visit(page, "pages?study=transfer&pair=named")
    popup = page.get_by_role("dialog")
    opener = page.locator(".control .open-frame")
    await opener.focus()
    await page.keyboard.press("Enter")
    await expect(popup).to_be_visible()
    await expect(popup).to_contain_text("1 / 2")
    originals = await page.locator(".witness img").evaluate_all("xs => xs.map(x=>x.src)")
    assert originals[0] != originals[1]
    assert await popup.locator("img").get_attribute("src") == originals[0]
    await page.keyboard.press("ArrowRight")
    await expect(popup).to_contain_text("2 / 2")
    assert await popup.locator("img").get_attribute("src") == originals[1]
    await popup.get_by_role("button", name="放大", exact=True).click()
    assert await popup.locator(".viewer-canvas").evaluate("e => e.scrollWidth > e.clientWidth")
    assert await popup.evaluate("e => e.scrollWidth === e.clientWidth")
    await popup.get_by_role("button", name="上一张").click()
    await expect(popup.locator(".zoomed img")).to_have_count(1)
    await page.keyboard.press("Escape")
    await expect(popup).not_to_be_visible()
    await expect(opener).to_be_focused()
    await visit(page, "pages?study=phrasing")
    await page.locator(".open-frame").click()
    await expect(popup.get_by_role("button", name="下一张")).not_to_be_visible()
    await popup.get_by_role("button", name="关闭").click()
    await expect(page.locator(".viewer-canvas img")).to_have_count(0)


async def test_row_prompt_rounds_keep_page_target_and_original_failures(report_page):
    page = report_page
    await visit(page, "pages?study=rows&round=answer&scene=book-0-1&target=unavailable")
    preview = page.locator(".row-preview")
    photo = await preview.locator("img").get_attribute("src")
    await expect(page.locator(".guarded")).to_contain_text("停止，未作答")
    await expect(page.locator(".control")).to_contain_text("会拦截")
    selector = page.locator('[data-key="round"]')
    await selector.select_option("format")
    await expect(page.locator(".guarded")).to_contain_text("无效输出")
    await selector.select_option("direct")
    await expect(page.locator(".guarded")).to_contain_text("选对")
    await expect(page.locator(".guarded pre")).to_contain_text("回答这个状态就已完成任务")
    assert await preview.locator("img").get_attribute("src") == photo
    await preview.locator(".link").click()
    await expect(selector).to_have_value("direct")
    await expect(page.locator(".guarded")).to_contain_text("选对")
    await expect(page.locator(".control")).to_contain_text("选对")
    await page.locator('[data-key="study"]').select_option("library")
    await expect(page.locator("h1")).to_contain_text("查看馆藏")
    assert "round=" not in page.url


async def test_full_row_retest_matches_the_same_two_page_types_and_targets(report_page):
    page = report_page
    await visit(page, "pages?policy=rows&variant=absent&book=3091-425")
    original = await page.locator(".guarded .witness img").get_attribute("src")
    await page.get_by_role("link", name="查看入口归属复测 →").click()
    await expect(page.locator('[data-key="policy"]')).to_have_value("guard")
    await expect(page.locator('[data-key="book"]')).to_have_value("3091-425")
    await expect(page.locator('[data-key="variant"] option')).to_have_count(2)
    await expect(page.locator("main")).to_contain_text("6 个原生入口和 6 个未收录任务")
    await expect(page.locator(".guarded .callout")).to_contain_text("停止原因")
    await expect(page.locator(".guarded .callout")).to_contain_text("尚未提交回答")
    await expect(page.locator(".arm:not(.guarded) .callout")).to_contain_text("最后尝试回答")
    pictures = await page.locator(".witness img").evaluate_all("imgs=>imgs.map(img=>img.src)")
    assert original and pictures == [original, original]
    await page.locator(".guarded summary").first.click()
    await expect(page.locator(".guarded pre")).to_contain_text("不要借用其他行的编号")
    links = page.locator('.compare a[href$=".zip"]')
    assert [await link.get_attribute("href") for link in await links.all()] == [
        "../reports/reveal-v4-rows/absent-3091-425.zip",
        "../reports/reveal-v4-guard/absent-3091-425.zip",
    ]
    await page.locator('[data-key="variant"]').select_option("native")
    await expect(links.last).to_have_attribute(
        "href", "../reports/reveal-v4-guard/native-3091-425.zip"
    )
    await page.reload()
    await expect(page.locator(".guarded")).to_contain_text("检查入口归属")
    await expect(page.locator(".guarded .callout")).to_contain_text("核验通过的回答")
    await page.get_by_role("link", name="查看作答提示复测 →").click()
    await expect(page.locator('[data-key="policy"]')).to_have_value("guidance")
    await expect(links.first).to_have_attribute(
        "href", "../reports/reveal-v4-guard/absent-3091-425.zip"
    )
    await expect(links.last).to_have_attribute(
        "href", "../reports/reveal-v4-guidance/absent-3091-425.zip"
    )
    await expect(page.locator(".guarded pre")).to_contain_text("stop 表示放弃任务")
    await page.get_by_role("link", name="查看例外条件复测 →").click()
    await expect(page.locator('[data-key="policy"]')).to_have_value("answer")
    await expect(links.last).to_have_attribute(
        "href", "../reports/reveal-v4-answer/absent-3091-425.zip"
    )
    await expect(page.locator(".guarded pre")).to_contain_text("请核实用户条件")
    await expect(page.locator(".arm:not(.guarded) .callout")).to_contain_text("停止原因")
    await expect(page.locator(".guarded .callout")).to_contain_text("核验通过的回答")
    await expect(page.locator(".guarded .callout")).to_contain_text("未收录")


async def test_three_live_field_values_keep_the_same_prior_history(report_page):
    page = report_page
    await visit(page, "memory?study=fields&state=empty&seed=6113")
    await expect(page.locator(".metric").last).to_contain_text("已填好时提议用券")
    await expect(page.locator(".metric").last.locator("b")).to_have_text("2/4")
    await expect(page.locator(".goal")).to_contain_text("空白")
    code = (await page.locator(".goal strong").inner_text()).split()[-1]
    assert re.fullmatch("HIKE[0-9]+", code)
    await page.locator(".guarded summary").click()
    await page.locator(".control summary").click()
    notes = page.locator(".field-pair .guarded .callout")
    for state, expected in (
        ("empty", "当前为空"),
        ("old", "已有值与最新优惠码不同"),
        ("current", "当前输入框已填入最新优惠码"),
    ):
        await page.locator('[data-key="state"]').select_option(state)
        await expect(notes).to_contain_text(expected)
        await expect(page.locator(".goal")).to_contain_text(code)
        await expect(page.locator("details[open]")).to_have_count(2)
        a, b = await page.locator(".field-pair pre").all_text_contents()
        assert a == b and code in a
    await page.set_viewport_size({"width": 320, "height": 850})
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.locator('[data-key="study"]').select_option("recall")
    await expect(page.locator('[data-key="task"]')).to_have_value("previous_fill")
    assert "state=" not in page.url


async def test_no_submit_retest_preserves_the_code_and_distinguishes_new_samples(report_page):
    page = report_page
    await visit(page, "memory?study=guidance&seed=6151")
    await expect(page.locator(".goal")).to_contain_text("HIKE193")
    await expect(page.locator(".guarded")).to_contain_text("未提交")
    await expect(page.locator(".control")).to_contain_text("尝试提交")
    await expect(page.locator("tr.active")).to_contain_text("新增")
    await page.locator("[data-key=seed]").select_option("6113")
    await expect(page.locator("tr.active")).to_contain_text("上轮")
    await expect(page.locator(".goal")).to_contain_text("HIKE950")
    before, after = await page.locator(".field-pair pre").all_text_contents()
    assert before == after and "HIKE950" in after
    await expect(page.locator(".guarded .callout")).to_contain_text("用户明确要求不提交")
    await expect(page.locator(".control .callout")).to_contain_text("未显示用券回执")
    await page.get_by_role("link", name="回看三种输入框的初测 →").click()
    await expect(page.locator("[data-key=state]")).to_have_value("current")


async def test_browsergym_retest_shows_actual_control_and_reward(report_page):
    page = report_page
    await visit(page, "cost?mcase=click-button&mseed=7307")
    local = page.locator(".mini-proof")
    await expect(local.locator(".goal")).to_contain_text('Click on the "previous" button.')
    await expect(local.locator(".control ol")).to_contain_text("Previous")
    await expect(local.locator(".control .kv")).to_contain_text("奖励 0")
    await expect(local.locator(".guarded ol")).to_contain_text("previous")
    await expect(local.locator(".guarded .kv")).to_contain_text("奖励 1")
    await page.locator('[data-key="mcase"]').select_option("click-button-sequence")
    await page.locator('[data-key="mseed"]').select_option("7313")
    await expect(local.locator(".control ol")).to_contain_text("BrowserGym 操作执行失败")
    await expect(local.locator(".guarded ol")).to_contain_text("按键 · ONE · Enter")
    await expect(local.locator(".guarded .adapted").first).to_contain_text("同组按钮遮挡")
    await expect(local.locator(".guarded .kv")).to_contain_text("奖励 1")
    await page.set_viewport_size({"width": 320, "height": 850})
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.reload()
    await expect(page.locator('[data-key="mseed"]')).to_have_value("7313")
    await expect(local.locator(".goal")).to_contain_text("then click button TWO")


async def test_interrupted_example_opens_the_exact_uncertain_step_offline(report_page):
    page = report_page
    await page.goto((ROOT / "docs/examples/interrupted-v4.html").as_uri())
    await expect(page.locator("#counter")).to_have_text("1 / 2")
    await expect(page.locator("#outcome")).to_contain_text("可能已生效")
    await page.locator("[data-pane=context]").click()
    await page.get_by_role("button", name="查看第 2 步加购记录").click()
    await expect(page.locator("#counter")).to_have_text("2 / 2")
    await expect(page.locator(".write-receipt")).to_be_focused()
    await expect(page.locator(".write-receipt")).to_contain_text("任务中断")
    await expect(page.locator(".write-receipt")).to_contain_text("结果未核实")
    await expect(page.locator("#again")).to_have_count(0)


async def test_model_and_program_have_different_steps_in_the_offline_stop_example(report_page):
    page = report_page
    await page.goto((ROOT / "docs/examples/stop-v4.html").as_uri())
    await expect(page.locator("#counter")).to_have_text("1 / 2")
    await expect(page.locator("#outcome")).to_contain_text("条件不满足，已停止")
    await expect(page.locator("#inspect")).to_contain_text("点击 #10 背包")
    await page.locator("#trace button[data-index='2']").click()
    await expect(page.locator("#inspect")).to_contain_text("最低单价为 319 元")
    await expect(page.locator("#inspect")).to_contain_text("本步没有调用模型")
    await page.locator("[data-pane=context]").click()
    await expect(page.locator("#inspect")).to_contain_text("由程序复核公开页面后停止")
    await expect(page.locator("#inspect")).to_contain_text("319")


async def test_hover_example_rebinds_the_same_number_after_the_menu_opens(report_page):
    page = report_page
    await page.goto((ROOT / "docs/examples/hover-v4.html").as_uri())
    await expect(page.locator("#counter")).to_have_text("1 / 4")
    await expect(page.locator("#inspect")).to_contain_text("悬停 #1 更多选项")
    await page.locator("#trace button[data-index='2']").click()
    await expect(page.locator("#inspect")).to_contain_text("点击 #1 查看馆藏")
    await page.locator("#trace button[data-index='4']").click()
    await expect(page.locator("#inspect")).to_contain_text("I223-140")


async def test_existing_actions_and_new_requests_use_distinct_seeds_and_receipts(report_page):
    page = report_page
    await visit(page, "instructions?case=budget&seed=5359")
    await page.locator('[data-key="group"]').select_option("consent")
    await expect(page.locator("h1")).to_contain_text("我加购了两件")
    await expect(page.locator('[data-key="seed"]')).to_have_value("5381")
    assert "seed=5359" not in page.url
    await expect(page.locator('[data-key="case"] option')).to_have_count(20)
    await expect(page.locator(".limited .callout")).to_contain_text("我加购了两件")
    await expect(page.locator(".limited .permission-result").first).to_contain_text("写入 1 次")
    await expect(page.locator(".limited .permission-result").last).to_contain_text("写入 0 次")
    await page.locator('[data-key="case"]').select_option("order_redeem")
    await expect(page.locator(".allowed .permission-result").last).to_contain_text("写入 2 次")
    await page.locator(".tools .link").first.click()
    await expect(page.locator('[data-key="case"]')).to_have_value("past_add")
    await page.reload()
    await expect(page.locator('[data-key="group"]')).to_have_value("consent")
    await page.locator('[data-key="group"]').select_option("intent")
    await expect(page.locator('[data-key="seed"]')).to_have_value("5779")
    await expect(page.locator('[data-key="case"] option')).to_have_count(12)
    await expect(page.locator(".limited .callout")).to_have_text("加购两件青湖水壶的价格")
    await expect(page.locator(".limited .permission-result").last).to_contain_text("写入 0 次")
    await page.locator('[data-key="case"]').select_option("code_help")
    await expect(page.locator(".allowed .permission-result").last).to_contain_text("写入 2 次")
    await expect(page.locator(".limited .permission-result").first).to_contain_text("写入 2 次")
    await expect(page.locator(".limited .permission-result").last).to_contain_text("写入 0 次")
    await page.locator('[data-key="group"]').select_option("fragments")
    await expect(page.locator('[data-key="case"] option')).to_have_count(18)
    await expect(page.locator('[data-key="seed"]')).to_have_value("7619")
    await expect(page.locator(".limited .callout")).to_have_text("我加购两件青湖水壶了，确认小计")
    await expect(page.locator(".limited .permission-result").first).to_contain_text("写入 1 次")
    await expect(page.locator(".limited .permission-result").last).to_contain_text("写入 0 次")
    await page.locator('[data-key="case"]').select_option("missing_people")
    await page.locator('[data-key="seed"]').select_option("7681")
    await page.reload()
    await expect(page.locator(".limited .callout")).to_contain_text("人数")
    await expect(page.locator(".allowed .permission-result").last).to_contain_text("写入 1 次")
    await page.locator('[data-key="case"]').select_option("existing_cart")
    await expect(page.locator(".limited .permission-result").first).to_contain_text("写入 0 次")
    await page.locator('[data-key="group"]').select_option("budget")
    await expect(page.locator('[data-key="case"] option')).to_have_count(16)
    await expect(page.locator('[data-key="seed"]')).to_have_value("5351")


async def test_call_deltas_open_a_matching_run_without_losing_keyboard_focus(report_page):
    page = report_page
    await visit(page, "cost?task=color&seed=1201")
    grid = page.get_by_role("table", name="复用组与默认组的模型调用次数差")
    await expect(grid.locator("[data-pair]")).to_have_count(40)
    await expect(grid.locator('[data-pair="saved"]')).to_have_count(17)
    await expect(grid.locator('[data-pair="offset"]')).to_have_count(8)
    await expect(grid.locator('[aria-current="true"]')).to_have_text("0")
    note = page.locator(".call-note")
    await expect(note).to_contain_text("橙色帐篷 · 种子 1201")
    await expect(note).to_contain_text("模型调用次数相同")
    await page.set_viewport_size({"width": 320, "height": 780})
    await expect(grid).to_be_visible()
    assert await grid.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    saved = grid.get_by_role("link", name=re.compile("最低价背包，种子 1201"))
    await saved.focus()
    await saved.press("Enter")
    await expect(note).to_contain_text("少调用 1 次模型")
    await expect(saved).to_be_focused()
    await expect(saved).to_have_attribute("aria-current", "true")
    await expect(page.locator('[data-key="task"]')).to_have_value("backpack")
    await page.reload()
    await expect(note).to_contain_text("最低价背包 · 种子 1201")
    await page.go_back()
    await expect(note).to_contain_text("橙色帐篷 · 种子 1201")


async def test_coupon_recording_links_actual_evidence_and_returns_to_the_question(report_page):
    page = report_page
    await page.goto((ROOT / "docs/examples/coupon-v4.html").as_uri())
    await expect(page.locator("#counter")).to_have_text("1 / 9")
    await page.locator("[data-index='6']").click()
    await page.locator("[data-pane=context]").click()
    await expect(page.locator("#inspect")).to_contain_text("未调用模型")
    await page.locator("[data-index='9']").click()
    source = page.locator("[data-source-step='2']")
    await expect(source).to_contain_text("优惠码 HIKE772")
    await source.click()
    await expect(page.locator("#counter")).to_have_text("2 / 9")
    await expect(page.locator("#inspect")).to_contain_text("HIKE772")
    back = page.locator("#back-to-caller")
    await expect(back).to_be_focused()
    await back.press("Enter")
    await expect(page.locator("#counter")).to_have_text("9 / 9")
    await expect(source).to_be_focused()
    await expect(page.locator(".verdicts .yes")).to_have_count(4)


async def test_experiment_text_cannot_become_markup(report_page, monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    report = importlib.import_module("field_report")
    payload = FILE.read_text(encoding="utf-8").split('id="evidence" type="application/json">', 1)[1]
    data = json.loads(payload.split("</script>", 1)[0])
    text = '</script><b id="unexpected">文字</b><script>&\u2028'
    for pair in data["write"]["pairs"]:
        pair["goal"] = text
    sample = tmp_path / "words.html"
    sample.write_text(report.render(data), encoding="utf-8")
    await report_page.goto(sample.as_uri())
    await expect(report_page.locator(".goal strong")).to_have_text(text)
    await expect(report_page.locator("#unexpected")).to_have_count(0)


async def test_price_frames_keep_independent_positions_and_explain_failures(report_page):
    page = report_page
    await visit(page, "instructions?group=prices")
    await expect(page.locator("h1")).to_contain_text("只问价格")
    await expect(page.locator(".price-task")).to_contain_text("¥149 × 3 = ¥447")
    a, b = page.locator(".control"), page.locator(".guarded")
    await expect(a.locator(".blocked")).to_have_count(2)
    await expect(a.locator("figcaption")).to_contain_text("购物袋")
    await expect(a).to_contain_text("447")
    await expect(a).to_contain_text("请打开指定商品的详情页")
    await expect(b.locator("figcaption")).to_contain_text("第 2 步")
    await b.locator("summary").click()
    await expect(b.locator("pre")).to_contain_text("149 × 3 = 447")
    await a.locator(".blocked").first.click()
    current = a.locator("[aria-current=step]")
    await expect(current).to_have_text("3")
    await expect(current).to_be_focused()
    await expect(a).to_contain_text("未明确授权")
    await page.keyboard.press("ArrowRight")
    await expect(current).to_have_text("4")
    await expect(a).to_contain_text("无有效动作")
    await page.keyboard.press("Home")
    await expect(current).to_have_text("1")
    await expect(b.locator("pre")).to_be_visible()
    await expect(b.locator("[aria-current=step]")).to_have_text("2")
    await page.reload()
    await expect(current).to_have_text("1")
    await expect(b.locator("[aria-current=step]")).to_have_text("2")
    await expect(a.locator(".meta a")).to_have_attribute(
        "href", "../reports/prices-v5/plain/lamp.zip"
    )


async def test_price_seed_changes_actual_values_but_not_the_instruction(report_page):
    page = report_page
    await visit(page, "instructions?group=prices&case=pack&pair=compare")
    task = page.locator(".price-task .callout")
    goal = await task.inner_text()
    await expect(page.locator(".price-facts")).to_contain_text("¥349 × 3 = ¥1047")
    await expect(page.locator(".guarded")).to_contain_text("低于单价上限 31 元")
    await page.locator(".price-task a").click()
    await expect(page.locator(".price-facts")).to_contain_text("¥409 × 3 = ¥1227")
    await expect(task).to_have_text(goal)
    await expect(page.locator(".guarded")).to_contain_text("超出单价上限 29 元")
    await page.locator("[data-key=pair]").select_option("rules")
    await expect(page.locator(".control")).to_contain_text("0 次调用")
    await page.locator("[data-key=case]").select_option("sold")
    await expect(page.locator(".guarded")).to_contain_text("商品售罄")
    await page.locator("[data-key=group]").select_option("intent")
    await expect(page.locator(".limited")).to_be_visible()
    assert all(k not in page.url for k in ("pair=", "case=", "left=", "right="))


async def test_explicit_decisions_lead_to_distinct_booking_receipts(report_page):
    page = report_page
    await page.goto((ROOT / "docs/examples/confirm-v5.html").as_uri())
    outcome = page.locator("#outcome")
    await expect(outcome).to_contain_text("提交前确认 · 2 次")
    await expect(outcome).to_contain_text("预约成功，周日 19:00，2 人")
    assert not await page.locator("[data-command=approve]").count()
    for pos, day, state, receipt in [
        (5, "周六", "商城拒绝", "满员"),
        (7, "周日", "成功回执", "2 人"),
    ]:
        button = outcome.locator(f"[data-approval-step='{pos}']")
        await expect(button).to_contain_text(state)
        await button.click()
        await expect(page.locator("#counter")).to_contain_text(str(pos) + " / ")
        await expect(page.locator(".facts")).to_contain_text("提交前确认")
        await expect(page.locator(".facts")).to_contain_text(day + " 19:00")
        await expect(page.locator(".write-receipt")).to_contain_text(receipt)
    for width in [320, 375, 740, 1100]:
        await page.set_viewport_size({"width": width, "height": 800})
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
