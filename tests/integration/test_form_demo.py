"""Published table-to-form examples must match the recorded actions, including failures."""

import importlib
import json
from pathlib import Path

import pytest
from playwright.async_api import expect

from webpilot.web.reliability import script_hash

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "docs/forms.html"


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("build_form_demo")


def payload(html):
    return json.loads(html.partition('type="application/json">')[2].partition("</script>")[0])


def test_form_page_is_reproducible_untrusted_text_is_inert(demo):
    html = DEMO.read_text("utf-8")
    assert html == demo.build()
    script = html.rpartition("<script>")[2].partition("</script>")[0]
    assert "script-src '" + script_hash(script.encode()) + "'" in html
    assert "connect-src 'none'" in html and "form-action 'none'" in html
    assert "%%" not in html and "MIT License" in html
    data = payload(html)
    note = "</script><p>External label</p>%%SCRIPT%%"
    data["dev"]["items"][0]["rows"][0][1] = note
    rendered = demo.render_experiment("forms", data)
    assert note not in rendered
    assert payload(rendered) == data


def test_every_episode_reports_the_actual_model_steps_and_costs(demo):
    data = payload(DEMO.read_text("utf-8"))
    assert len(data["dev"]["items"]) == 12
    assert len(data["holdout"]["items"]) == 36
    for split, part in data.items():
        for name, report in demo.compare(split).items():
            for row, page in zip(report.trials, part["items"], strict=True):
                assert page["key"] == f"{split}/{row.seed}/{len(page['labels'])}"
                assert page["goal"] == row.result.goal
                run = page["runs"][name]
                assert run["tokens"] == row.result.metrics.usage.tokens
                assert run["calls"] == row.result.metrics.usage.calls
                assert run["passed"] == demo.won(row)
                assert run["reward"] == (int(demo.won(row)) if row.result.check else None)
                for step, trace in zip(run["steps"], row.trace, strict=True):
                    assert (step["element"], step["value"], step["code"], step["tokens"]) == (
                        trace.element,
                        trace.value,
                        trace.outcome,
                        trace.tokens,
                    )
                    assert ("id" in step) == ("before" in step) == (name != "original")


@pytest.mark.browser
@pytest.mark.parametrize("width,height", [(1366, 820), (320, 568)])
async def test_form_walkthrough_failure_practice_and_holdout_are_offline(browser, width, height):
    page = await browser.new_page(offline=True, viewport={"width": width, "height": height})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("request", lambda r: errors.append(r.url) if r.url.startswith("http") else None)
    await page.goto(DEMO.as_uri())
    await expect(page.locator("#sample option")).to_have_count(48)
    await expect(page.locator("#progress")).to_have_text("第 4 / 6 步")
    await expect(page.locator("#explanation")).to_contain_text("从 Shanon 改成了 Male")
    await expect(page.locator("#boxes .value")).to_have_text(["Male", "red"])
    await expect(page.locator("#source .wanted")).to_contain_text("First name")
    await expect(page.locator("#source .other")).to_contain_text("Gender")
    await page.locator("#prev").click()
    await expect(page.locator("#explanation")).to_contain_text("提交按钮不能填入文字")
    await expect(page.locator("#matched")).to_have_text("2/2 项匹配")
    await page.locator("#steps button").last.click()
    await expect(page.locator("#replayed")).to_contain_text("奖励 0")
    await page.locator("[data-mode=paired]").click()
    await expect(page.locator("#progress")).to_have_text("第 3 / 3 步")
    await expect(page.locator("#replayed")).to_contain_text("奖励 1")
    assert page.url.endswith("#dev/202/2/paired/3")
    await page.locator("[data-mode=practice]").click()
    edits = page.locator("#boxes input")
    await edits.first.fill("shanon")
    await edits.first.press("Enter")
    await expect(edits.last).to_be_focused()
    await edits.last.fill("red")
    await edits.last.press("Enter")
    await expect(edits.first).to_have_attribute("aria-invalid", "true")
    await expect(page.locator("#matched")).to_have_text("1/2 项匹配")
    await page.locator("#source button").filter(has_text="Shanon").click()
    await expect(edits.first).to_have_attribute("aria-invalid", "false")
    await expect(page.locator("#verify")).to_be_focused()
    await page.keyboard.press("Enter")
    await expect(page.locator("#explanation strong")).to_have_text("全部匹配")
    await page.locator("#reset").click()
    await expect(edits.first).to_be_focused()
    await expect(edits.last).to_have_value("")
    await page.locator("#sample").select_option("holdout/601/1")
    await expect(edits).to_have_count(1)
    await expect(page.locator("[data-mode=labels]")).to_be_hidden()
    await page.locator("#source button").filter(has_text="Russian").click()
    await page.locator("#verify").click()
    await expect(page.locator("#matched")).to_have_text("1/1 项匹配")
    await page.locator("#show-answer").click()
    await expect(page.locator("#progress")).to_have_text("第 2 / 2 步")
    await page.locator("#next-sample").click()
    await expect(page.locator("#sample")).to_have_value("holdout/601/2")
    await page.locator("[data-group=holdout]").click()
    await expect(page.locator("#stats h3 strong")).to_have_text(["27/36 通过", "36/36 通过"])
    await expect(page.locator("#stats .usage")).to_have_text(["96,305 Token", "56,521 Token"])
    await page.locator("#raw summary").click()
    await expect(page.locator("#logs h3")).to_have_count(2)
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await page.goto(DEMO.as_uri() + "#holdout/607/2/labels/1")
    await expect(page.locator("#progress")).to_have_text("第 1 / 3 步")
    assert page.url.endswith("#holdout/607/2/paired/1")
    await page.reload()
    await expect(page.locator("#matched")).to_have_text("1/2 项匹配")
    assert not errors
    await page.close()
