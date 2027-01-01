"""Public form-change decisions and receipts must trace back to browser events."""

import importlib
import json
from pathlib import Path

import pytest
from playwright.async_api import expect

from webpilot.web.reliability import script_hash

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "docs/changes.html"


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("build_changes_demo")


def payload(html):
    return json.loads(html.partition('type="application/json">')[2].partition("</script>")[0])


def test_change_records_are_inert_and_reproducible(demo):
    html = DEMO.read_text("utf-8")
    assert html == demo.build()
    script = html.rpartition("<script>")[2].partition("</script>")[0]
    assert "script-src '" + script_hash(script.encode()) + "'" in html
    assert "connect-src 'none'" in html and "form-action 'none'" in html
    assert "%%" not in html
    data = payload(html)
    label = "</script><p>New label</p>%%SCRIPT%%"
    data["items"]["extra"]["snapshots"][1]["labels"].append(label)
    rendered = demo.render_experiment("changes", data)
    assert label not in rendered
    assert payload(rendered) == data


def test_every_change_matches_the_six_runs_and_independent_single_actions(demo):
    data = payload(DEMO.read_text("utf-8"))
    assert len(data["items"]) == 16
    for version in ("original", "refresh", "bounded"):
        single = data["actions"][version]
        assert single == {
            "total": 76,
            "needed": 46,
            "held": 0,
            "stale": 46 if version == "original" else 0,
        }
        for actor in ("model", "local"):
            results = demo.audited_records(version, actor)
            assert {score.change for _, score in results} == set(data["items"])
            totals = data["summary"][actor][version]
            for metric in ("calls", "tokens", "images"):
                assert totals[metric] == sum(getattr(score, metric) for _, score in results)
            assert (totals["ready"], totals["lost"]) == (11, 5)
            for evidence, score in results:
                item = data["items"][score.change]
                assert item["snapshots"] == evidence["snapshots"]
                run = item["runs"][actor][version]
                assert run["events"] == evidence["events"]
                assert run["submitted"] == any(e[0] == "submit" for e in run["events"])
                if version == "bounded":
                    assert (item["decision"] != "wait") == score.passed
                    assert (item["decision"] == "send") == (score.passed and len(run["steps"]) == 1)
                for step, trace in zip(run["steps"], evidence["trace"], strict=True):
                    assert step["field"] == trace["element"]
                    for field in ("tool", "outcome", "value", "tokens"):
                        assert step[field] == trace[field]


@pytest.mark.browser
@pytest.mark.parametrize("width,height", [(1366, 820), (320, 568)])
async def test_form_changes_choices_replay_and_hash_are_offline(browser, width, height):
    page = await browser.new_page(offline=True, viewport={"width": width, "height": height})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("request", lambda r: errors.append(r.url) if r.url.startswith("http") else None)
    await page.goto(DEMO.as_uri() + "#__proto__/constructor/toString")
    await expect(page.locator("#scenario option")).to_have_count(16)
    await expect(page.locator("#scenario")).to_have_value("source")
    await expect(page.locator("#before td").first).to_have_text("P8")
    await expect(page.locator("#after td.diff")).to_have_text("P9")
    await expect(page.locator("#after .field code")).to_have_text(["R5", "P8"])
    await expect(page.locator("#clear")).to_be_hidden()
    await page.locator("[data-action=send]").click()
    await expect(page.locator("#feedback")).to_contain_text("建议选择 · 修正填写后提交")
    await page.locator("[data-action=edit]").click()
    await expect(page.locator("#feedback")).to_contain_text("判断正确")
    await expect(page.locator("#answered")).to_have_text("首答正确 0/1")
    await page.locator("#see").click()
    await expect(page.locator("#result-title")).to_be_focused()
    await expect(page.locator("#steps li")).to_have_count(3)
    await expect(page.locator("#steps li").first).to_contain_text("未发出")
    await expect(page.locator("#events .event").last).to_contain_text("Seat P9")
    await page.locator("[data-version=original]").click()
    await expect(page.locator("#events .event")).to_contain_text("Seat P8")
    await expect(page.locator("#conclusion")).to_contain_text("任务失败")
    await page.locator(".recap [data-advance]").click()
    await expect(page.locator("#scenario")).to_have_value("clock")
    await expect(page.locator("#question-title")).to_be_focused()
    await page.locator("[data-action=send]").click()
    await expect(page.locator("#answered")).to_have_text("首答正确 1/2")
    await page.locator("#again" if width == 320 else "#next").click()
    await expect(page.locator("#scenario")).to_have_value("duplicate")
    await page.locator("[data-action=wait]").click()
    await expect(page.locator("#answered")).to_have_text("首答正确 2/3")
    await page.locator("[data-version=refresh]").click()
    assert page.url.endswith("#duplicate/model/refresh")
    await expect(page.locator("#steps li")).to_have_count(4)
    await expect(page.locator("#events .event b")).to_have_text(["输入", "输入", "提交"])
    await expect(page.locator("#usage")).to_contain_text("3,394 tokens")
    await page.locator("[data-version=bounded]").click()
    await expect(page.locator("#steps li").last).to_contain_text("停止操作")
    await expect(page.locator("#events")).to_contain_text("没有收到")
    await expect(page.locator("#conclusion")).to_contain_text("仍记为失败")
    await page.locator("[data-actor=local]").click()
    await expect(page.locator("#usage")).to_contain_text("0 次调用")
    await expect(page.locator("#summary .stats").last).to_contain_text("11 / 11")
    await page.locator("summary").first.click()
    await expect(page.locator("#single .stats").first).to_contain_text("46 / 46")
    await page.locator("#back").click()
    await page.locator("#clear").click()
    await expect(page.locator("[data-action]").first).to_be_focused()
    await expect(page.locator("#answered")).to_have_text("共 16 题")
    await page.locator("#scenario").select_option("space")
    await expect(page.locator("#after .field code.diff")).to_have_text("R5␣")
    await page.goto(DEMO.as_uri() + "#label/model/refresh")
    await expect(page.locator("#after .field span.diff")).to_have_text("Class")
    await expect(page.locator("#events .event").last).to_contain_text("Class P8")
    await expect(page.locator("#source-link a")).to_have_count(0)
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors
    await page.close()
