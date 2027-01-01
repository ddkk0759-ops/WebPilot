"""A visible state change, not a proposed click, advances exploration."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from webpilot.agent.context import Turn, make_context
from webpilot.agent.memory import TraceMemory
from webpilot.agent.model import SYSTEM, system_prompt
from webpilot.agent.panels import PanelProgress, panel_headings
from webpilot.browser.perception import fingerprint
from webpilot.eval.gym_worker import Episode
from webpilot.eval.miniwob import MiniwobPlanner
from webpilot.models import Action, Decision, Element, Observation, Outcome, Tool

GOAL = 'Switch between the tabs to find and click on the link "Item!".'
ACCORDION = 'Expand the sections below, to find and click on the link "Item!".'


def group(active=1, names=("other",)):
    tabs = [
        Element(id=i, name=f"Area {i}", role="tab", panel_active=i == active, ref=f"a{i}")
        for i in range(1, 4)
    ]
    links = [
        Element(id=i, name=name, role="link", ref=f"a{i}") for i, name in enumerate(names, start=4)
    ]
    return Observation(
        url="miniwob://fixture",
        title="Example",
        channels=["dom", "ax"],
        elements=tabs + links,
        text=" ".join(names),
    )


@pytest.mark.parametrize("goal", [GOAL, ACCORDION])
def test_only_opened_panels_are_recorded_and_unrelated_pages_clear_the_history(goal):
    progress = PanelProgress()
    closed = group(0, ())
    assert progress.choose(goal, closed).target.id == 1
    progress.observe(closed)
    progress.observe(group(1))
    progress.observe(group(1))
    assert progress.choose(goal, closed).target.id == 2
    progress.observe(group(2))
    assert progress.choose(goal, closed).target.id == 3
    assert progress.choose(goal, group(3)).target is None
    assert progress.choose(goal, group(3, ("Item", "Item!", "item!"))).target.id == 5
    assert progress.choose(goal, group(1, ("Item!", "Item!"))).target is None
    other = group(3)
    other.url = "miniwob://second"
    assert progress.choose(goal, other).target.id == 1
    other.url = closed.url
    other.elements.reverse()
    progress.observe(other)
    assert progress.choose(goal, closed).target.id == 1
    progress.observe(group(1))
    progress.observe(closed.model_copy(update={"channels": ["vision"]}))
    assert progress.choose(goal, closed).target.id == 1


def test_failed_proposal_and_loop_detection_do_not_invent_open_panels():
    mem = TraceMemory(recent=1, goal=GOAL)
    decision = Decision(intent="查找", action=Action(tool="click", target=2))
    for code in ("not_sent", "loop", "gym_action", "ok"):
        mem.remember(group(1), decision, Outcome(ok=code == "ok", code=code, detail=code))
    assert mem.panels.choose(GOAL, group(1)).target.id == 2
    assert mem.compressions
    assert "请 click 编号 [3]" in make_context(GOAL, group(2), mem, 2400, 4)
    assert "请 click 编号" not in make_context(ACCORDION, group(2), mem, 2400, 4)
    assert fingerprint(group(1)) != fingerprint(group(2))


@pytest.mark.parametrize(
    "change",
    [
        {"url": "https://example.org/"},
        {"truncated": True},
        {"modal": True},
        {"channels": ["ax"]},
        {"channels": ["vision"]},
        {"channels": []},
    ],
)
def test_panel_advice_never_leaks_across_perception_channels_or_urls(change):
    obs = group().model_copy(update=change)
    assert not panel_headings(obs)
    assert PanelProgress().choose(GOAL, obs) is None
    assert system_prompt(obs) == SYSTEM
    assert "请 click 编号" not in make_context(GOAL, obs, TraceMemory(goal=GOAL), 2400, 4)


@pytest.mark.parametrize(
    "change",
    [
        {"disabled": True},
        {"sensitive": True},
        {"visible": False},
        {"role": "button"},
        {"panel_active": None},
        {"panel_active": True},
        {"name": "Area 1"},
        {"name": ""},
        {"id": 1},
    ],
)
def test_invalid_or_ambiguous_controls_get_no_advice(change):
    obs = group()
    obs.elements[1] = obs.elements[1].model_copy(update=change)
    assert not panel_headings(obs)
    assert system_prompt(obs) == SYSTEM
    assert not panel_headings(group(0, ("premature",)))
    assert not panel_headings(group(1, ()))


def test_current_controls_and_visible_text_must_fit_and_no_page_text_becomes_instruction():
    mem = TraceMemory(goal=GOAL)
    obs = group(1, ("Item!", "only page text"))
    prompt = make_context(GOAL, obs, mem, 2400, 8)
    assert "直接 click 编号 [4]" in prompt
    assert "[1] click Area 1 区域已展开" in prompt
    assert "only page text" not in system_prompt(obs)
    assert system_prompt(obs).splitlines()[:2] == SYSTEM.splitlines()[:2]
    assert system_prompt(obs) == system_prompt(group(0, ()))
    assert "切换到标签页" not in system_prompt(obs)
    assert mem.panels.choose(GOAL + " Send.", obs) is None
    obs.text += "x" * 5000
    assert "直接 click" not in make_context(GOAL, obs, mem, 1000, 8)
    assert "panel_active" not in obs.elements[-1].model_dump()
    assert obs.elements[1].model_dump()["panel_active"] is False


async def test_rule_policy_only_attempts_a_unique_match():
    obs = group(1, ("Item!", "Item!"))
    turn = Turn(GOAL, obs, TraceMemory(goal=GOAL), 8, 8000, "")
    assert (await MiniwobPlanner().decide(turn)).action.tool == Tool.STOP


@pytest.mark.parametrize(
    "proposal", [{"tool": "click", "target": 4}, {"tool": "press", "target": 1, "value": "Enter"}]
)
def test_panel_change_between_decision_and_execution_refreshes_without_sending(
    monkeypatch, proposal
):
    episode = Episode.__new__(Episode)
    episode.env = Mock()
    episode.page = Mock()
    episode.obs = group(1, ("Item!",))
    episode.dom = {"panels": {"links": [{"bid": "a4", "name": "Item!"}]}}
    refresh = Mock()
    monkeypatch.setattr(episode, "_update", refresh)
    monkeypatch.setattr("webpilot.eval.gym_worker.read_dom", lambda page: {"panels": None})
    result = episode.act(proposal)
    assert result["code"] == "not_sent" and result["changed"] and not result["done"]
    episode.env.step.assert_not_called()
    refresh.assert_called_once_with(episode.env.unwrapped._get_obs.return_value)
