"""Audit the held-out comparison from the source records through offline navigation."""

import hashlib
import importlib
import json
from pathlib import Path

import pytest
from playwright.async_api import expect

from webpilot.web.reliability import script_hash

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "docs/grid.html"


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("build_grid_demo")


def payload():
    text = DEMO.read_text("utf-8")
    return json.loads(
        text.partition('<script id="records" type="application/json">')[2].partition("</script>")[0]
    )


def test_public_comparison_uses_complete_records_and_identical_browser_settings(demo):
    text = DEMO.read_text("utf-8")
    assert text == demo.build()
    script = text.rpartition("<script>")[2].partition("</script>")[0]
    assert "script-src '" + script_hash(script.encode()) + "'" in text
    assert "connect-src 'none'" in text
    assert "%%" not in text
    report = payload()
    tasks = [task for page in report["pages"] for task in page["tasks"]]
    assert len(tasks) == 24
    assert {t["id"] for t in tasks} == {q.name for q in demo.questions("holdout")}
    versions = []
    for i, file in enumerate(("baseline-holdout", "updated-holdout")):
        header, rows = demo.read(demo.DATA / (file + ".jsonl"))
        versions.append(header)
        for start in ("live", "neighbor"):
            totals = report["scores"][i][start]
            subset = [r for r in rows if r.start == start]
            assert totals["questions"] == len(subset) == 24
            assert totals["requests"] == sum(row.usage.calls for row in subset)
            assert totals["input"] + totals["output"] == sum(row.usage.tokens for row in subset)
            assert totals["success"] == sum(task[start][i]["pass"] for task in tasks)
            assert totals["both_on_page"] == sum(
                all(task[start][i]["pass"] for task in sheet["tasks"]) for sheet in report["pages"]
            )
        by_question = {(r.id, r.start): r for r in rows}
        for task in tasks:
            for start in ("live", "neighbor"):
                public = task[start][i]
                real = by_question[(task["id"], start)]
                assert public["calls"] == real.usage.calls and public["images"] == real.usage.images
                decisions = real.moves[int(start == "neighbor") :]
                assert (
                    hashlib.sha256(public["context"].encode()).hexdigest() == decisions[0].context
                )
                assert public["withImage"] == bool(decisions[0].image)
                assert [step["value"] for step in public["steps"]] == [
                    move.proposal or "" for move in decisions
                ]
                assert [step["code"] for step in public["steps"]] == [
                    move.outcome for move in decisions
                ]
    with pytest.raises(ValueError):
        demo.check_pair(versions[0], versions[0])
    with pytest.raises(ValueError):
        demo.check_pair(versions[0], versions[1].model_copy(update={"browser": "another"}))


def test_context_replay_rejects_edits_and_swapped_inputs(demo):
    header, rows = demo.read(demo.DATA / "updated-holdout.jsonl")
    data = demo.Inputs.model_validate_json((demo.DATA / "updated-inputs.json").read_bytes())
    data.match(header, rows)
    with pytest.raises(ValueError):
        data.match(header, rows[:-1])
    with pytest.raises(ValueError):
        data.match(header, rows[::-1])
    data.items[0].image = "1" * 64
    with pytest.raises(ValueError):
        data.match(header, rows)
    data.items[0].image = rows[0].moves[0].image
    data.items[0].context += " changed"
    with pytest.raises(ValueError):
        data.match(header, rows)
    data.system = "unreviewed"
    with pytest.raises(ValueError, match="固定提示"):
        demo.compare("holdout", rows, rows, (data, data))


def test_table_notes_and_proposals_cannot_end_the_data_block(demo):
    data = payload()
    note = "</script><img src=x onerror=alert(1)>"
    data["pages"][0]["tasks"][0]["live"][0]["steps"][0]["value"] = note
    html = demo.render(data)
    assert note not in html
    assert (
        json.loads(html.partition('type="application/json">')[2].partition("</script>")[0]) == data
    )


@pytest.mark.browser
@pytest.mark.parametrize("width,height", [(1360, 860), (360, 720)])
async def test_offline_switches_keep_the_exact_paired_answer_and_deep_link(browser, width, height):
    page = await browser.new_page(offline=True, viewport={"width": width, "height": height})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda item: errors.append(item.text) if item.type == "error" else None)
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    data = payload()
    await page.goto(DEMO.as_uri())
    await expect(page.locator("#goal")).to_have_text(data["pages"][0]["tasks"][0]["goal"])
    await page.locator("#explain a").click()
    await expect(page.locator("#injected")).to_be_visible()
    await expect(page.locator(".trace").last.locator("li").first).to_contain_text("与所问字段不符")
    await expect(page.locator(".trace").last.locator("li").last).to_contain_text("核验通过")
    await page.go_back()
    await expect(page.locator("#injected")).to_be_hidden()
    await page.locator("#next").click()
    await expect(page.locator("#sheet")).to_have_value("1")
    await page.locator("#previous").click()
    await expect(page.locator("#sheet")).to_have_value("0")
    await page.locator("#sheet").select_option("11")
    await page.locator("#original summary").click()
    for side in (0, 1):
        q = data["pages"][-1]["tasks"][side]
        await page.locator(f'[data-side="{side}"]').click()
        await expect(page.locator("#goal")).to_have_text(q["goal"])
        await expect(page.locator("#answer")).to_have_text(q["answer"])
        await expect(page.locator("td.picked")).to_have_text(q["answer"])
        await expect(page.locator("td.other")).to_have_text(q["wrong"])
    await page.locator('[data-start="neighbor"]').click()
    await expect(page.locator("#injected")).to_contain_text(q["wrong"])
    assert page.url.endswith("#neighbor/" + q["id"])
    await page.reload()
    await expect(page.locator("#goal")).to_have_text(q["goal"])
    await page.locator("#inputs > summary").click()
    await page.locator("#systems summary").click()
    await expect(page.locator("#contexts pre")).to_have_count(2)
    assert await page.locator("#instructions pre").all_text_contents() == data["systems"]
    assert await page.locator("#contexts pre").all_text_contents() == [
        trial["context"] for trial in q["neighbor"]
    ]
    for index, trial in enumerate(q["neighbor"]):
        card = page.locator(".trace").nth(index)
        await expect(card.locator("li")).to_have_count(len(trial["steps"]) or 1)
        await expect(card.locator(".cost")).to_contain_text(f"{trial['calls']} 次调用")
    await page.locator('[data-start="live"]').click()
    await expect(page.locator("#injected")).to_be_hidden()
    assert await page.locator("#contexts pre").all_text_contents() == [
        trial["context"] for trial in q["live"]
    ]
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors
    await page.close()
