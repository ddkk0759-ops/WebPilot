"""Every visible choice has a V10 observation, with a separate V9 model comparison."""

import importlib
import json
import shlex
from pathlib import Path

import pytest
from playwright.async_api import expect

from webpilot import cli
from webpilot.browser.lookup import lookup_local, read_csv
from webpilot.web.reliability import script_hash

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "docs/lookup.html"


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("build_lookup_demo")


def test_lookup_page_keeps_raw_data_inert_and_verifies_both_studies(demo):
    html = DEMO.read_text("utf-8")
    assert html == demo.build()
    script = html.rpartition("<script>")[2].partition("</script>")[0]
    assert "script-src '" + script_hash(script.encode()) + "'" in html
    assert "connect-src 'none'" in html and "form-action 'none'" in html
    data = json.loads(html.partition('type="application/json">')[2].partition("</script>")[0])
    evidence = demo.Study.model_validate_json(demo.DATA.read_bytes())
    assert len(data["pages"]) == 24
    for sheet in data["pages"].values():
        assert len(sheet["cases"]) == 4
        for item in sheet["records"]:
            row = evidence.results[item["number"] - 1]
            assert item["field"] == row.query.name
            assert item["filters"] == {c.column: c.value for c in row.query.conditions}
            assert item["answer"] == row.result.answer
            if item["position"]:
                r, c = item["position"]
                assert sheet["rows"][r - 2][c - 1] == item["answer"]
            if row.followup:
                assert item["after"] == row.followup.answer
    assert data["pages"]["workshop/3"]["cases"]["1"]["original"]["answers"] == ["R-151"] * 3


@pytest.mark.browser
async def test_all_480_views_cover_exactly_the_432_observations(browser):
    page = await browser.new_page(offline=True)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    await page.goto(DEMO.as_uri())
    result = await page.evaluate("""() => {
      const $ = s => document.querySelector(s), all = s => Array.from(document.querySelectorAll(s));
      const {pages} = JSON.parse($("#records").textContent);
      let n = 0;
      const seen = new Set();
      for (const p of Object.values(pages)) {
        for (const [side, q] of Object.entries(p.cases)) {
          const kinds = ["full", "absent", ...Object.keys(q.filters).map((_, i) => "drop" + i)];
          for (const mode of kinds) {
            const url = "#" + p.key + "/" + side + "/" + mode;
            history.replaceState(null, "", url);
            dispatchEvent(new Event("hashchange"));
            const id = Number($("#proof").textContent.split(" ")[1]);
            const r = p.records.find(x => x.number === id);
            const full = mode === "full";
            const match = (s, value) => $(s).textContent === value;
            if (!r || !match("#goal", q.goal) || !match("#answer", r.answer || "暂不作答") ||
                all(".match").length !== r.matches || r.field !== q.field ||
                all(".hit").length !== Number(full) ||
                (full && !match(".hit", r.answer)) ||
                !match(".wanted", q.field) ||
                $("#result").dataset.kind !== r.kind ||
                Object.entries(q.filters).some(([k, v], i) => mode === "drop" + i ?
                  k in r.filters : r.filters[k] !== v + (mode === "absent" && i === 0 ? "之外" : "")) ||
                !$("#command").textContent.includes("--field '" + q.field + "'") ||
                Object.entries(r.filters).some(([k,v]) =>
                  !$("#command").textContent.includes("--where '" + k + "=" + v + "'")))
              throw Error(url);
            n++;
            seen.add(id);
          }
        }
      }
      return [n, seen.size];
    }""")
    assert result == [480, 432]
    assert not errors
    await page.close()


@pytest.mark.browser
@pytest.mark.parametrize("width", [320, 1270])
async def test_clicking_a_filter_and_replaying_the_csv_download(browser, tmp_path, width):
    page = await browser.new_page(offline=True, viewport={"width": width, "height": 810})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: errors.append(req.url) if req.url.startswith("http") else None)
    await page.goto(DEMO.as_uri() + "#__proto__/1/2/abc")
    await expect(page.locator("#answer")).to_have_text("R-167")
    await expect(page.locator("td.miss")).to_have_text("R-151")
    await expect(page.locator("td.diff")).to_have_text("钳工")
    last = page.locator("#filters button").last
    await last.focus()
    await page.keyboard.press("Space")
    await expect(page.locator("#answer")).to_have_text("暂不作答")
    await expect(last).to_be_focused()
    await expect(page.locator("tr.match")).to_have_count(2)
    await expect(page.locator("#reason")).to_contain_text("主动输入")
    assert page.url.endswith("#workshop/3/1/drop2")
    await page.locator("#absent").click()
    await expect(page.locator("#count")).to_have_text("0 行符合")
    await page.go_back()
    await expect(page.locator("#count")).to_have_text("2 行符合")
    await page.locator("#restore").click()
    await expect(page.locator("#answer")).to_have_text("R-167")
    await page.locator("#swap-row").click()
    await expect(page.locator("#answer")).to_have_text("R-147")
    await page.locator("#swap-column").click()
    await expect(page.locator("#answer")).to_have_text("P-160")
    await page.locator(".replicate summary").click()
    async with page.expect_download() as action:
        await page.locator("#csv").click()
    saved = await action.value
    target = tmp_path / saved.suggested_filename
    await saved.save_as(target)
    args = cli.parser().parse_args(shlex.split(await page.locator("#command").inner_text())[1:])
    query = cli.field_query(args.field, args.where)
    assert args.csv == Path(target.name) and args.json
    result = await lookup_local(browser, query, read_csv(target))
    assert result.answer == "P-160"
    await page.select_option("#page", "shuttle/2")
    await expect(page.locator("#table-title")).to_have_text("接驳时刻表")
    await page.locator("#filters button").last.click()
    await expect(page.locator("#reason")).to_contain_text("追问")
    await page.locator("#next").click()
    await expect(page.locator("#page")).to_have_value("shuttle/3")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors
    await page.close()
