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


@pytest.mark.parametrize("recovers,limit", [(True, 5), (False, 5), (False, 2)])
async def test_lost_pairing_waits_once_then_resumes_or_stops_without_model_calls(recovers, limit):
    from webpilot.agent.loop import AgentLoop
    from webpilot.eval.report import TraceCollector
    from webpilot.models import Budget, Check, Outcome, RunRequest, Tool, Usage

    class Planner:
        usage = Usage(calls=1, input_tokens=12, output_tokens=2)
        calls = 0

        async def decide(self, turn):
            assert not turn.obs.form_lost
            self.calls += 1
            return Decision(intent="提交", action=Action(tool=Tool.CLICK, target=3))

    class Environment:
        def __init__(self):
            self.dispatches = []
            self.forces = []
            self.done = False

        async def observe(self, goal, *, force_vision):
            self.forces.append(force_vision)
            obs = ready()
            obs.form_lost = bool(self.dispatches) and not (
                recovers and Tool.WAIT in self.dispatches
            )
            return obs

        async def act(self, decision, observation):
            self.dispatches.append(decision.action.tool)
            if len(self.dispatches) == 1:
                return Outcome(ok=False, changed=True, code="not_sent", detail="原文变化")
            if decision.action.tool == Tool.CLICK:
                assert not observation.form_lost and recovers
                self.done = True
            else:
                assert decision.action.tool == Tool.WAIT and observation.form_lost
            return Outcome(ok=True, changed=recovers, detail="已执行")

        def terminal(self):
            return Check(passed=True, detail="完成") if self.done else None

    env = Environment()
    planner = Planner()
    log = TraceCollector(record_usage=True)
    run = RunRequest(goal=GOAL, policy="model", budget=Budget(steps=limit))
    result = await AgentLoop("recovery", run, log, engine="browsergym").drive(env, planner)
    assert not any(env.forces)
    assert planner.calls == result.metrics.usage.calls == (2 if recovers else 1)
    assert result.metrics.actions == len(env.dispatches) - 1
    assert result.metrics.replans == 1
    assert log.trace[0].outcome == "not_sent"
    if limit > 2:
        assert log.trace[1].tool == "wait"
        assert log.trace[1].usage.calls == 0
    else:
        assert len(log.trace) == 2
    if recovers:
        assert log.trace[-1].outcome == "reward"
        assert result.status == "succeeded"
    else:
        assert result.error_code == "stopped"
        assert log.trace[-1].usage.calls == 0
        assert "停止提交" in result.reason
