import os

import pytest

from webpilot.config import Settings
from webpilot.eval.gym import check_gym, run_gym
from webpilot.eval.miniwob import CORE_TASKS, PANEL_TASKS, PANELS_SHA256, TASKS, fixture_digest
from webpilot.eval.report import TraceCollector
from webpilot.models import Mode, Policy, Status

pytestmark = pytest.mark.gym


@pytest.fixture(scope="module", autouse=True)
def gym_available():
    try:
        check_gym(TASKS)
    except ValueError as error:
        if os.environ.get("WEBPILOT_REQUIRE_GYM") == "1":
            raise
        pytest.skip(str(error))


def test_navigation_benchmark_uses_the_expected_pages_and_ui_support_files():
    assert fixture_digest(check_gym(PANEL_TASKS), PANEL_TASKS) == PANELS_SHA256


@pytest.mark.parametrize("cases", [CORE_TASKS, TASKS, ("read-table",), ("click-link",)])
def test_benchmark_records_a_fingerprint_of_the_actual_html_and_scripts(cases):
    from webpilot.eval.benchmark import metadata
    from webpilot.eval.miniwob import CATALOG_SHA256, FIXTURE_SHA256, REVISION, fixture_digest
    from webpilot.eval.report import Experiment

    runtime = metadata(Experiment(suite="miniwob", policy="local", cases=cases), Settings()).runtime
    digest = fixture_digest(check_gym(), cases)
    expected = FIXTURE_SHA256 if set(cases) <= set(CORE_TASKS) else CATALOG_SHA256
    assert runtime["miniwob_sha256"] == digest
    assert runtime["miniwob"] == (REVISION if digest == expected else "custom")
    if not os.getenv("MINIWOB_URL") and os.getenv("WEBPILOT_REQUIRE_GYM") == "1":
        assert digest == expected


@pytest.mark.parametrize("name", TASKS)
async def test_minimum_browsergym_subset_has_positive_environment_rewards(name):
    events = TraceCollector()
    result = await run_gym(name, seed=42, settings=Settings(), events=events)
    assert result.status == Status.SUCCEEDED, result.reason
    assert result.engine == "browsergym"
    assert result.check.independent and result.check.passed
    assert result.check.evidence[0] == "browsergym/miniwob." + name
    assert result.check.evidence[1] == "seed=42"
    assert result.metrics.usage.calls == 0 and result.metrics.steps == len(events.trace)
    assert events.trace[-1].outcome == "reward"
    if name in {"read-table", "read-table-2"}:
        assert events.trace[0].element.startswith("[1]")
        assert result.metrics.vision_steps == 0
        assert [step.tool for step in events.trace] == (
            ["fill", "click"] if name == "read-table" else ["fill", "fill", "click"]
        )
        if name == "read-table-2":
            assert events.trace[0].element == "[1] Gender（按同排相邻标签推断）"
            assert events.trace[1].element == "[2] Language（按同排相邻标签推断）"


async def test_gym_fusion_inputs_are_recordable_without_model_calls():
    class Frames(TraceCollector):
        def __init__(self):
            super().__init__()
            self.frames = []

        async def observed(self, index, observation):
            self.frames.append(observation.preview)
            assert observation.image == observation.preview
            assert observation.channels == ["dom", "ax", "vision"]

    events = Frames()
    result = await run_gym(
        "click-test", seed=27, mode=Mode.FUSION, record=True, events=events, settings=Settings()
    )
    assert result.status == Status.SUCCEEDED
    assert all(frame and frame.startswith(b"\xff\xd8") for frame in events.frames)
    assert result.metrics.vision_steps == len(events.frames) == 1
    assert result.metrics.usage.images == 0


@pytest.mark.model
async def test_gym_configured_model():
    result = await run_gym("click-test", policy=Policy.MODEL, mode=Mode.AUTO)
    assert result.status == Status.SUCCEEDED, result.reason
    assert result.check.independent and result.check.passed
    assert result.metrics.usage.calls >= 1


async def test_gym_replans_after_premature_submit_without_losing_episode():
    import re

    from webpilot.agent.loop import AgentLoop
    from webpilot.eval.gym import GymEnv
    from webpilot.models import Action, Decision, RunRequest, Usage

    class Premature:
        usage = Usage()

        async def decide(self, turn):
            submit = next(e for e in turn.obs.elements if e.name == "Submit")
            if turn.memory.step != 1:
                return Decision(intent="提交", action=Action(tool="click", target=submit.id))
            assert "暂勿提交" in turn.memory.replan
            target = next(e for e in turn.obs.elements if e.role == "textbox")
            value = re.search('"(.*?)"', turn.goal)[1]
            return Decision(
                intent="纠正漏填", action=Action(tool="fill", target=target.id, value=value)
            )

    env = GymEnv("enter-text", 42, Mode.AUTO, False)
    collector = TraceCollector()
    try:
        task = RunRequest(goal=await env.start())
        result = await AgentLoop("demo", task, collector, engine="browsergym").drive(
            env, Premature()
        )
    finally:
        await env.close()
    assert result.status == Status.SUCCEEDED
    assert result.metrics.actions == 2 and result.metrics.replans == 1
    assert [item.outcome for item in collector.trace] == ["precondition", "ok", "reward"]


@pytest.mark.parametrize("task", ["click-test-2", "click-button-sequence"])
async def test_partially_overlapping_buttons_keep_the_same_target_and_get_reward(task):
    collector = TraceCollector()
    result = await run_gym(task, seed=7313, mode=Mode.AUTO, events=collector)
    assert result.status == Status.SUCCEEDED and result.check.independent, result.reason
    first = collector.trace[0]
    assert (first.tool, first.element, first.value) == ("press", "ONE", "Enter")
    assert "按钮中心" in first.adapted
    assert result.metrics.replans == 0 and collector.trace[-1].outcome == "reward"
    if task == "click-button-sequence":
        assert collector.trace[1].tool == "click" and collector.trace[1].element == "TWO"


async def test_only_partially_exposed_sibling_buttons_are_eligible_for_enter(browser):
    from webpilot.eval.gym_worker import _READ_DOM

    page = await browser.new_page()
    try:
        for offset, tag, outer, expected in (
            (16, "button", "section", True),
            (30, "button", "section", False),
            (0, "button", "section", False),
            (12, "div", "section", False),
            (12, "button", "form", False),
        ):
            await page.set_content(
                "<style>[bid]{position:absolute;left:5px;top:5px;width:40px;height:40px}</style>"
                f"<{outer}><button bid='1'>A</button>"
                f"<{tag} style='left:{5 + offset}px' bid='2'>B</{tag}></{outer}>"
            )
            nodes = (await page.evaluate(_READ_DOM))["nodes"]
            assert nodes[0]["centerCovered"] is expected
    finally:
        await page.close()


async def test_letter_case_mismatch_cannot_end_the_real_episode_with_a_wrong_click():
    from webpilot.agent.loop import AgentLoop
    from webpilot.eval.gym import GymEnv
    from webpilot.models import Action, Decision, RunRequest, Usage

    class Ambiguous:
        usage = Usage()

        async def decide(self, turn):
            assert "大小写完全相符" in turn.context
            name = "Previous" if turn.memory.step == 0 else "previous"
            target = next(e.id for e in turn.obs.elements if e.name == name)
            return Decision(intent="按标签选择", action=Action(tool="click", target=target))

    session = GymEnv("click-button", 7307, Mode.AUTO, False)
    collector = TraceCollector()
    try:
        request = RunRequest(goal=await session.start())
        loop = AgentLoop("a" * 32, request, collector, engine="browsergym")
        result = await loop.drive(session, Ambiguous())
    finally:
        await session.close()
    assert result.status == Status.SUCCEEDED and result.metrics.actions == 1
    assert [entry.outcome for entry in collector.trace] == ["precondition", "reward"]


async def test_standalone_gym_replay_uses_real_viewport_and_reward(browser, tmp_path):
    from playwright.async_api import expect

    from webpilot import cli

    target = tmp_path / "miniwob.html"
    args = cli.parser().parse_args(
        ["gym", "--case", "enter-text", "--json", "--replay", str(target)]
    )
    assert await cli.gym_one(args, Settings(data_dir=tmp_path)) == 0
    context = await browser.new_context(offline=True)
    page = await context.new_page()
    await page.goto(target.as_uri())
    await expect(page.locator("#counter")).to_have_text("1 / 2")
    await expect(page.locator(".run-tags")).to_contain_text("BrowserGym")
    await expect(page.locator("#outcome")).to_contain_text("奖励 1")
    await expect(page.locator("#viewport img")).to_be_visible()
    await expect(page.locator("#viewport .target")).to_be_visible()
    await page.locator("#expand").click()
    for selector in ("#viewport", "dialog .viewport"):
        ratio_error = await page.locator(selector).evaluate("""area => {
            const img = area.querySelector('img');
            return Math.abs(area.clientWidth/area.clientHeight - img.naturalWidth/img.naturalHeight);
        }""")
        assert ratio_error < 0.01
    await page.keyboard.press("Escape")
    await page.locator("#next").click()
    await expect(page.locator("#counter")).to_have_text("2 / 2")
    await expect(page.locator("#inspect")).to_contain_text("奖励 1")
    await context.close()


@pytest.mark.parametrize(
    ("name", "visited"),
    [("click-tab-2", ["Tab #2"]), ("click-collapsible-2-nodelay", ["Section #1", "Section #2"])],
)
async def test_development_pages_advance_only_after_visible_state_changes(
    name, visited, monkeypatch
):
    from webpilot.eval.miniwob import MiniwobPlanner

    steps = TraceCollector()
    decide = MiniwobPlanner.decide

    async def check_instruction(self, turn):
        assert turn.goal == turn.memory.facts.goal
        assert "请 click 编号" in turn.context or "直接 click 编号" in turn.context
        return await decide(self, turn)

    monkeypatch.setattr(MiniwobPlanner, "decide", check_instruction)
    result = await run_gym(name, seed=42, settings=Settings(), events=steps)
    assert result.status == Status.SUCCEEDED, result.reason
    assert result.check.evidence[-1] == "reward=1"
    assert [step.element for step in steps.trace] == [*visited, "dignissim"]
    assert all(step.tool == "click" for step in steps.trace)
    assert result.metrics.usage.calls == 0
