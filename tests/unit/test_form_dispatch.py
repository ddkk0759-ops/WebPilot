"""One browser action per fresh form observation."""

from copy import deepcopy

import pytest

from webpilot.agent.forms import submission_issue
from webpilot.eval.gym import GymEnv
from webpilot.eval.gym_worker import same_form
from webpilot.models import Action, Decision, Element, Mode, Observation

GOAL = "Enter the value that corresponds with each label into the form and submit when done."


def ready():
    return Observation(
        title="Board",
        url="miniwob://test",
        form_rows=3,
        text="Seat\tP8\nRoute\tR5\nGate\tE3\nTimer: 01:20",
        channels=["dom", "ax"],
        elements=[
            Element(id=1, role="textbox", name="Route", value="R5"),
            Element(id=2, role="textbox", name="Seat", value="P8"),
            Element(id=3, role="button", name="Submit"),
        ],
    )


def previous(obs):
    return dict(text=obs.text, formRows=3, form={"busy": False, "controls": ["a", "b", "c"]})


@pytest.mark.parametrize("value", [" R5", "R5 ", "R5\t", " R5 "])
def test_observed_input_survives_wire_roundtrip_and_exact_readback(value):
    obs = ready()
    obs.elements[0].value = value
    restored = Observation.model_validate_json(obs.model_dump_json())
    assert restored.elements[0].value == value
    for action in (Action(tool="click", target=3), Action(tool="press", target=2, value="Enter")):
        assert submission_issue(GOAL, restored, action)
        assert not submission_issue(GOAL, ready(), action)


@pytest.mark.parametrize(
    "change",
    ["no_fields", "dialog", "new_control", "missing", "duplicate", "changed", "unsafe", "key"],
)
def test_lost_stale_or_ambiguous_source_is_rejected(change):
    obs = ready()
    old = previous(obs)
    current = deepcopy(old)
    if change == "no_fields":
        current["form"] = None
    elif change == "dialog":
        current["form"]["busy"] = True
    elif change == "new_control":
        current["form"]["controls"].append("d")
    elif change == "missing":
        current["formRows"] = 0
    elif change == "duplicate":
        current["text"] = obs.text.replace("Gate", "SEAT")
    elif change == "changed":
        current["text"] = obs.text.replace("P8", "P9")
    elif change == "unsafe":
        current["text"] = obs.text.replace("P8", "<missing>")
    else:
        current["text"] = obs.text.replace("Seat", "Section")
    assert not same_form(GOAL, obs, old, current)


def test_ignores_reordering_and_clock_but_only_ignores_unused_cells_if_bound():
    obs = ready()
    old = previous(obs)
    current = {**old, "text": "Gate\tE3\nRoute\tR5\nSeat\tP8\nTimer: 01:19"}
    for channels in (["dom"], ["ax"], ["vision"]):
        obs.channels = channels
        assert same_form(GOAL, obs, old, current)
        unused = {**current, "text": current["text"].replace("E3", "E4")}
        assert same_form(GOAL, obs, old, unused) == ("dom" in channels)
        moved = {**current, "text": current["text"].replace("R5", "R7")}
        assert not same_form(GOAL, obs, old, moved)


async def test_worker_result_and_caller_reusing_an_observation_both_fail_closed(monkeypatch):
    env = GymEnv("read-table-2", 42, Mode.AUTO, False)
    attempts = []

    async def exchange(cmd):
        if cmd["op"] == "observe":
            return dict(observation=ready().model_dump(mode="json"), frame="")
        attempts.append(cmd)
        if len(attempts) == 1:
            return dict(
                code="not_sent", ok=False, error="请重新观察", changed=True, done=False, reward=0
            )
        return dict(ok=True, error="", changed=True, done=True, reward=1)

    monkeypatch.setattr(env, "_exchange", exchange)
    submit = Decision(action=Action(tool="click", target=3), intent="提交")
    first = await env.observe(GOAL)
    second = await env.observe(GOAL)
    assert (await env.act(submit, first)).code == "not_sent" and not attempts
    stale = await env.act(submit, second)
    assert stale.code == "not_sent" and stale.changed and not stale.ok
    assert env.terminal() is None
    assert (await env.act(submit, second)).code == "not_sent"
    assert len(attempts) == 1
    fresh = await env.observe(GOAL)
    assert (await env.act(submit, fresh)).ok
    assert env.terminal().passed
    assert (await env.act(submit, await env.observe(GOAL))).code == "not_sent"
    assert len(attempts) == 2
