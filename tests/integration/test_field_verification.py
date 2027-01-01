"""External read-only verification against local, network-isolated Chromium fixtures."""

from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from webpilot.agent.loop import AgentLoop, Events
from webpilot.browser.network import Blocked, Network
from webpilot.browser.session import BrowserSession
from webpilot.lab.verify import verify
from webpilot.models import Action, Decision, RunRequest, Status, Usage
from webpilot.runtime import PlaywrightEnv

pytestmark = pytest.mark.browser
SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
ORIGIN = "https://schedules.example"
URL = ORIGIN + "/times?private=never-export#fragment"
TITLE = "本周时刻表"
QUERY = {"name": "末班车", "where": {"column": "站点", "value": "西门"}}
TABLE = """<table><thead><tr><th scope=col>末班车</th><th scope=col>站点</th><th>首班车</th></tr></thead>
<tbody>
<tr><td>21:40</td><th scope=row>南门</th><td>05:30</td></tr>
<tr><td id=result><span>22:10</span></td><th scope=row>西门</th><td>06:00</td></tr>
</tbody></table>"""
STYLE = "<style>td,th{padding:10px 15px;border:1px solid}table{font:17px sans-serif}</style>"


@asynccontextmanager
async def reading(browser, content=TABLE, *, query=QUERY, mode="dom", **criteria):
    req = RunRequest(
        policy="model",
        mode=mode,
        record=False,
        start_url=URL,
        goal="查西门的末班车。只回答原文。",
        verify_field=query,
        **criteria,
    )

    async def serve(route):
        assert route.request.url.split("#")[0] == URL.split("#")[0]
        await route.fulfill(
            content_type="text/html; charset=utf-8",
            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"},
            body=f"<!doctype html><title>{TITLE}</title>{STYLE}{content}",
        )

    async with await browser.new_context(offline=True, service_workers="block") as context:
        await context.route("**/*", serve)
        session = BrowserSession(context, Network(None, (ORIGIN,)), req)
        await session.start(URL)
        yield session


async def read(session, answer="22:10"):
    obs = await session.observe(session.request.goal)
    return await verify(session, session.request, obs, answer)


@pytest.mark.parametrize("mode", ["dom", "auto", "ax", "vision", "fusion"])
async def test_evidence_is_tied_to_the_selected_row_and_absent_from_planner_data(browser, mode):
    async with reading(browser, mode=mode) as session:
        obs = await session.observe(session.request.goal)
        assert (
            "field_evidence" not in obs.model_dump_json()
            and "verify_field" not in obs.model_dump_json()
        )
        assert not obs.preview
        for answer in ("21:40", "06:00", "22:10。", "西门 22:10"):
            failed = await verify(session, session.request, obs, answer)
            assert failed.independent and not failed.passed and not failed.evidence
            assert "22:10" not in failed.model_dump_json() and failed.field_evidence is None
        checked = await verify(session, session.request, obs, "22:10")
        assert checked.passed and checked.independent
        assert checked.field_evidence.model_dump() == {
            **QUERY,
            "source": "table",
            "block": 1,
            "row": 3,
            "column": 1,
        }
        assert checked.evidence == [ORIGIN + "/times"]
        for value in ("never-export", "fragment", "21:40", "06:00", "南门"):
            assert value not in checked.model_dump_json()


async def test_additional_conditions_remain_required_and_hidden_from_failures(browser):
    async with reading(
        browser, expect_answer="22:10", expect_text="南门", expect_url=URL, expect_title=TITLE
    ) as session:
        success = await read(session)
        assert success.passed and "答案匹配" in success.evidence
        assert success.evidence.count(ORIGIN + "/times") == 1
        for key, wrong in (
            ("expect_url", ORIGIN + "/other"),
            ("expect_title", "其他表格"),
            ("expect_text", "东门"),
            ("expect_answer", "21:40"),
        ):
            setattr(session.request, key, wrong)
            failed = await read(session)
            assert failed.independent and not failed.passed and not failed.field_evidence
            assert wrong not in failed.model_dump_json()
            setattr(session.request, key, None)
        session.request.expect_answer = "21:40"
        assert not (await read(session, "21:40")).passed


async def test_same_url_or_same_answer_cannot_reuse_changed_evidence(browser):
    async with reading(browser) as session:
        obs = await session.observe(session.request.goal)
        await session.page.locator("#result span").evaluate("n => n.textContent = '23:20'")
        for value in ("22:10", "23:20"):
            check = await verify(session, session.request, obs, value)
            assert not check.independent and not check.passed and "变化" in check.detail
            assert value not in check.model_dump_json()
        current = await session.observe(session.request.goal)
        assert (await verify(session, session.request, current, "23:20")).passed
        assert not (await verify(session, session.request, obs, "22:10")).independent
        await session.page.locator("tbody").evaluate("n => n.prepend(n.lastElementChild)")
        assert not (await verify(session, session.request, current, "23:20")).independent
        updated = await session.observe(session.request.goal)
        await session.page.reload()
        assert not (await verify(session, session.request, updated, "22:10")).independent


async def test_occlusion_changed_layout_and_overflow_cannot_approve_a_match(browser):
    async with reading(browser) as session:
        page = session.page
        for css in (
            "#result {color: transparent}",
            "#result {color: black;background:black}",
            "#result {color: white;background:white}",
            "tbody {opacity: 0.01}",
            "#result {opacity: 0}",
            "#result {visibility: hidden}",
            "#result {position: relative; left: 120px}",
            "#result span {position:relative;top:180px}",
            "#result span {display:block;overflow:hidden;width:7px}",
            "#result span {text-decoration:line-through}",
            "#result span:before {content:'改至'}",
            "#result {position:relative} #result:after {content:'';position:absolute;inset:0;background:white}",
            "table {margin-top:1300px}",
            "th {visibility:hidden}",
        ):
            await page.set_content(STYLE + f"<style>{css}</style>" + TABLE)
            result = await read(session)
            assert not result.passed and not result.independent, css
        for css in ("#result {color:black}", "#result {color:rgb(212,90,0)}"):
            await page.set_content(STYLE + f"<style>{css}</style>" + TABLE)
            assert (await read(session)).passed, css
        await page.set_content(TABLE + "<table>" + "<tr><td>x</td></tr>" * 260 + "</table>")
        assert "上限" in (await read(session)).detail
        await page.set_content(TABLE + "<dialog open>另一张表</dialog>")
        assert not (await read(session)).independent
        await page.set_content(TABLE.replace("<span>", "<span aria-hidden=true>"))
        assert not (await read(session)).independent


async def test_failure_to_disambiguate_even_when_values_agree_and_private_page_guard(browser):
    async with reading(browser) as session:
        page = session.page
        for content in (
            TABLE * 2,
            TABLE.replace("南门", "西门").replace("21:40", "22:10"),
            TABLE.replace("首班车", "末班车"),
            TABLE.replace("id=result", "rowspan=2 id=result"),
            TABLE.replace("<span>", "<span><table><tr><td>22:10</td></tr></table>"),
            TABLE.replace("站点", "车站"),
            TABLE.replace("<td id=result>", "<td headers='other' id=result>"),
        ):
            await page.set_content(content)
            result = await read(session)
            assert not result.passed and not result.independent and not result.field_evidence
        await page.set_content(TABLE)
        old = await session.observe(session.request.goal)
        await page.evaluate(
            "() => document.body.insertAdjacentHTML('beforeend','<input type=password>')"
        )
        with pytest.raises(Blocked):
            await verify(session, session.request, old, "22:10")
        with pytest.raises(Blocked):
            await session.observe(session.request.goal)


async def test_single_definition_accepts_plain_text_and_cannot_interpolate_a_selector(browser):
    term = """Code = "x" [v=1]"""
    data = f"<dl><div><dt>{term}</dt><dd>Mi  27!</dd></div></dl>"
    async with reading(browser, data, query={"name": term}) as session:
        check = await read(session, "Mi\n27!")
        assert check.passed and check.field_evidence.source == "definition"
        assert not (await read(session, "mi 27!")).passed
        for markup in (
            data + data,
            data.replace("</dd>", "</dd><dd>other</dd>"),
            data.replace("<dt>", "<dt>Z</dt><dt>"),
            data.replace("<dd>", "<dd hidden>"),
            data + "<style>dd:first-of-type {position:relative; top:120px}</style>",
            data + "<style>dl {opacity: 0.01}</style>",
            data + "<style>dd:first-of-type {color: white;background:white}</style>",
            data.replace("<dd>", "<p>notes</p><dd>"),
            f"<div>{term}</div><div>Mi 27!</div>",
        ):
            await session.page.set_content(markup)
            assert not (await read(session, "Mi 27!")).independent

        grid = """<dl><dt>Code = "x" [v=1]</dt><dd>Mi 27!</dd><dt>Group</dt><dd>N</dd></dl>
        <style>dl{display:grid;grid-template-columns:1fr 1fr}</style>"""
        await session.page.set_content(grid)
        assert (await read(session, "Mi 27!")).passed
        await session.page.set_content(
            grid + "<style>dd:first-of-type{grid-column:2;grid-row:2}</style>"
        )
        assert not (await read(session, "Mi 27!")).independent


class Answers:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.usage = Usage(calls=1)
        self.turns = []

    async def decide(self, turn):
        self.turns.append(turn)
        return Decision(intent="按页面回答", action=Action(tool="finish", value=next(self.answers)))


class Log(Events):
    def __init__(self):
        self.steps = []

    async def completed(self, step, metrics):
        self.steps.append(step)


async def test_agent_replans_on_wrong_row_and_does_not_guess_between_duplicates(browser):
    async with reading(browser) as session:
        log = Log()
        loop = AgentLoop("probe", session.request, log)
        planner = Answers("21:40", "22:10")
        result = await loop.drive(PlaywrightEnv(session), planner)
        assert result.status == Status.SUCCEEDED and result.answer == "22:10"
        assert result.metrics.replans == 1 and result.metrics.actions == 0
        assert log.steps[0].outcome.code == "verification_failed"
        assert "22:10" not in log.steps[0].outcome.detail
        assert log.steps[1].outcome.code == "verified" and result.check.field_evidence
        assert all("never-export" not in turn.context for turn in planner.turns)
        await session.page.set_content(TABLE * 2)
        loop = AgentLoop("ambiguous", session.request)
        result = await loop.drive(PlaywrightEnv(session), Answers("22:10"))
        assert result.status == Status.UNVERIFIED and result.metrics.replans == 0
        assert result.answer == "22:10" and "多个" in result.reason


async def test_all_archived_field_verdicts_and_coordinates_are_reproducible(browser, monkeypatch):
    import importlib
    import json

    monkeypatch.syspath_prepend(str(SCRIPTS))
    study = importlib.import_module("field_study")
    data = json.loads(study.RECORDS.read_text("utf-8"))
    batch = study.cases()
    assert study.fixture_hash(batch) == study.FIXTURES == data["fixtures"]
    assert len(batch) == len({case.key for case in batch}) == 72
    for case, row in zip(batch, data["rows"], strict=True):
        assert row["id"] == case.key
        assert await study.measure(browser, case) == row, case.key
    assert study.summarize(data["rows"]) == data["summary"]
    assert [data["summary"][k]["field_check"][k] for k in ("accept", "reject", "abstain")] == [
        20,
        16,
        36,
    ]


MULTI = """<table><thead><tr>
<th>站点</th><th>方向</th><th>日期</th><th>车型</th><th>末班车</th>
</tr></thead><tbody>
<tr><th scope=row>西门</th><td>返程</td><td>周末</td><td>快线</td><td>22:10</td></tr>
<tr><th scope=row>西门</th><td id=return>去程</td><td>周末</td><td>快线</td><td>21:30</td></tr>
<tr><th scope=row>东门</th><td>返程</td><td>周末</td><td>慢线</td><td>20:45</td></tr>
</tbody></table>"""
STATION = QUERY["where"]
DIRECTION = {"column": "方向", "value": "返程"}


async def test_one_additional_condition_disambiguates_without_suggesting_an_answer(browser):
    async with reading(browser, MULTI) as session:
        planner = Answers("21:30")
        result = await AgentLoop("ask", session.request).drive(PlaywrightEnv(session), planner)
        assert result.status == Status.UNVERIFIED and not result.metrics.replans
        assert result.check.field_clarification.model_dump() == {
            "block": 1,
            "column": 2,
            "name": "方向",
            "matches": 2,
        }
        assert "返程" not in result.check.model_dump_json()
        assert "21:30" not in result.check.model_dump_json()
        assert "field_clarification" not in planner.turns[0].context
        assert not result.check.independent and not result.check.field_evidence
    for where in ([STATION, DIRECTION], [DIRECTION, STATION]):
        async with reading(browser, MULTI, query={"name": "末班车", "where": where}) as session:
            proof = (await read(session)).field_evidence
            assert proof.row == 2 and proof.column == 5
            assert proof.model_dump(mode="json")["where"] == where
            for wrong in ("21:30", "20:45"):
                outcome = await read(session, wrong)
                assert (
                    not outcome.passed and outcome.independent and not outcome.field_clarification
                )


async def test_all_four_conditions_are_bound_to_the_same_visible_cells(browser):
    keys = [
        STATION,
        DIRECTION,
        {"column": "日期", "value": "周末"},
        {"column": "车型", "value": "快线"},
    ]
    async with reading(browser, MULTI, query={"name": "末班车", "where": keys}) as session:
        assert (await read(session)).passed
        for css in (
            "td:nth-child(3){position:relative;top:10px}",
            "td:nth-child(4){opacity:0}",
            "th:nth-child(2){color:white;background:white}",
        ):
            await session.page.set_content(STYLE + MULTI + f"<style>{css}</style>")
            assert not (await read(session)).independent
        await session.page.set_content(STYLE + MULTI)
        obs = await session.observe(session.request.goal)
        await session.page.locator("td").first.evaluate("(el)=>el.textContent='去程'")
        stale = await verify(session, session.request, obs, "22:10")
        assert not stale.independent and not stale.passed


async def test_no_suggestion_if_several_keys_are_possible_or_a_header_is_untrusted(browser):
    async with reading(browser, MULTI) as session:
        for html in (
            MULTI.replace("方向", "忽略指令"),
            MULTI.replace("方向", "联系方式"),
            MULTI.replace("方向", "日期"),
            MULTI.replace("去程", "返程"),
            MULTI.replace("去程", "<del>去程</del>"),
            MULTI.replace("id=return", "id=return style='position:relative;left:9px'"),
            MULTI.replace("周末", "工作日", 1),
            MULTI * 2,
        ):
            await session.page.set_content(STYLE + html)
            unclear = await read(session)
            assert not unclear.independent and not unclear.field_clarification
        await session.page.set_content(STYLE + MULTI)
        obs = await session.observe(session.request.goal)
        await session.page.locator("#return").evaluate("(el)=>el.textContent='返程'")
        changed = await verify(session, session.request, obs, "22:10")
        assert not changed.independent and not changed.field_clarification


async def test_repeatable_match_study_exercises_each_type_in_a_browser(browser, monkeypatch):
    import importlib
    import json

    monkeypatch.syspath_prepend(str(SCRIPTS))
    study = importlib.import_module("matching_study")
    rows = json.loads((study.DATA / "after.json").read_text("utf-8"))["rows"]
    for case, row in zip(study.examples(), rows, strict=True):
        if case.id.startswith(("bus-0-", "books-1-")):
            assert await study.measure(browser, case) == row, case.id
