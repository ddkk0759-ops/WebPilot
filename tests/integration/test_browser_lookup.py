"""Real Chromium: resolve one visible cell, or reveal no answer at all."""

import asyncio

import pytest

from webpilot.browser import lookup, network
from webpilot.browser.network import Blocked, Network
from webpilot.models import FieldQuery, RowCondition

pytestmark = pytest.mark.browser
HTML = lookup.render_table(lookup.SAMPLE)
ORIGIN = "https://table.example"


def ask(**conditions):
    return FieldQuery(
        name="末班车",
        where=tuple(RowCondition(column=k, value=v) for k, v in conditions.items()),
    )


async def test_lookup_local_respects_every_filter_and_reports_coordinates(browser):
    tasks = [
        ("西门", "返程", "周六", "18:00", 2),
        ("西门口", "返程", "周六", "18:20", 3),
        ("西门口", "去程", "周六", "18:45", 4),
        ("西门口", "返程", "周日", "18:05", 5),
        ("西门口", "去程", "周日", "18:50", 6),
    ]
    before = browser.contexts
    for station, direction, day, expected, row in tasks:
        request = ask(方向=direction, 日期=day, 站点=station)
        async with asyncio.timeout(12):
            result = await lookup.lookup_local(browser, request, HTML)
        proof = result.check.field_evidence
        assert result.answer == expected and result.check.passed and result.model_calls == 0
        assert result.check.evidence == ["本机表格"]
        assert (proof.block, proof.row, proof.column) == (1, row, 5)
        assert proof.where == request.where
    assert browser.contexts == before


async def test_only_one_sufficient_approved_column_can_trigger_a_question(browser):
    result = await lookup.lookup_local(browser, ask(站点="西门口", 日期="周六"), HTML)
    assert result.status == "unverified" and result.answer is None
    assert result.check.field_clarification.name == "方向"
    assert result.check.field_clarification.matches == 2
    assert all(v not in result.model_dump_json() for v in ("返程", "去程", "18:45", "18:20"))
    for query in [ask(站点="西门口"), ask(站点="西门", 日期="周日"), ask(日期="周五")]:
        unknown = await lookup.lookup_local(browser, query, HTML)
        assert unknown.answer is None and unknown.check.field_clarification is None
        assert not unknown.check.field_evidence and not unknown.check.evidence


@pytest.mark.parametrize("change", ["value", "order", "new_match", "covered", "renamed"])
async def test_recheck_does_not_return_a_stale_value_or_position(browser, monkeypatch, change):
    page = await browser.new_page(offline=True)
    await page.set_content(HTML)
    read = lookup._read
    seen = []

    async def simulate(page, query):
        reading = await read(page, query)
        if not seen:
            await page.evaluate(
                """change => {
              const row = document.querySelector("table").rows[2];
              if(change==="value") row.cells[4].textContent="23:01";
              if(change==="order") row.parentElement.append(row);
              if(change==="new_match") row.parentElement.append(row.cloneNode(true));
              if(change==="covered") row.cells[4].style.visibility="hidden";
              if(change==="renamed") row.cells[0].textContent="南门";
            }""",
                change,
            )
        seen.append(reading.candidate)
        return reading

    monkeypatch.setattr(lookup, "_read", simulate)
    result = await lookup.lookup_page(page, ask(站点="西门口", 日期="周六", 方向="返程"))
    assert len(seen) == 2 and seen[0] == "18:20"
    assert result.answer is None and result.status == "unverified"
    assert not result.check.passed and not result.check.field_evidence
    assert "18:20" not in result.model_dump_json() and "23:01" not in result.model_dump_json()
    await page.close()


async def test_no_action_when_the_table_shape_or_content_is_unsupported(browser):
    page = await browser.new_page(offline=True)
    query = ask(站点="西门口", 日期="周六", 方向="返程")
    for source in (
        HTML.replace("18:20", "待定"),
        HTML.replace("18:20", "请先登录"),
        HTML + "<button>继续</button>",
        HTML.replace("<table>", "<table aria-busy=true>"),
        HTML.replace("<th>方向", '<th colspan="1">方向'),
        HTML.replace("<td>18:20", '<td style="visibility:hidden">18:20'),
        HTML.replace("<table>", "<table style='margin-top:2000px'>"),
    ):
        await page.set_content(source)
        result = await lookup.lookup_page(page, query)
        assert result.answer is None and not result.check.passed
    with pytest.raises(ValueError, match="条件"):
        await lookup.lookup_page(page, FieldQuery(name="末班车"))
    await page.close()
    async with await browser.new_context(offline=True) as context:
        page = await context.new_page()
        await page.set_content(HTML)
        await context.new_page()
        assert (await lookup.lookup_page(page, query)).answer is None


async def test_url_shares_the_origin_boundary_disables_scripts_and_hides_query_strings(
    browser, monkeypatch
):
    seen = []

    async def resolve(host, **kwargs):
        assert host == "table.example"
        return "203.0.113.1"

    async def respond(self, route, item):
        assert item == ORIGIN
        seen.append(route.request.resource_type)
        body = HTML.replace('<meta http-equiv="Content-Security-Policy"', '<meta name="unused"')
        body += (
            '<script>document.querySelector("table").rows[2].cells[4].textContent="23:01"</script>'
        )
        await route.fulfill(content_type="text/html; charset=utf-8", body=body)

    monkeypatch.setattr(network, "resolve_public", resolve)
    monkeypatch.setattr(Network, "_remote", respond)
    query = ask(站点="西门口", 日期="周六", 方向="返程")
    url = ORIGIN + "/timetable?reference=hidden-fragment#not-for-output"
    before = browser.contexts
    with pytest.raises(Blocked):
        await lookup.lookup_url(browser, query, url, ())
    assert not seen
    result = await lookup.lookup_url(browser, query, url, (ORIGIN,))
    assert result.answer == "18:20" and result.check.evidence == [ORIGIN + "/timetable"]
    assert "hidden-fragment" not in result.model_dump_json()
    assert "not-for-output" not in result.model_dump_json()
    assert seen == ["document"] and browser.contexts == before


@pytest.mark.parametrize("failure", ["missing", "abort"])
async def test_failed_navigation_never_echoes_the_requested_address(browser, monkeypatch, failure):
    async def resolve(host, **kwargs):
        return "203.0.113.1"

    async def respond(self, route, item):
        if failure == "abort":
            await route.abort()
        else:
            await route.fulfill(status=404, body=HTML)

    monkeypatch.setattr(network, "resolve_public", resolve)
    monkeypatch.setattr(Network, "_remote", respond)
    url = ORIGIN + "/timetable?private-text"
    result = await lookup.lookup_url(browser, ask(站点="西门"), url, (ORIGIN,))
    assert result.status == "unverified" and "private-text" not in result.model_dump_json()
