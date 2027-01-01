"""Guard the paired feasibility protocol against changing two variables at once."""

import importlib
from pathlib import Path

import pytest

from webpilot.agent.context import constraints
from webpilot.agent.memory import TraceMemory
from webpilot.config import LAB_ORIGIN
from webpilot.lab.intent import parse_goal
from webpilot.lab.writes import WriteGuard
from webpilot.models import Budget, Element, Observation

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("constraint_study")


@pytest.mark.parametrize(("policy", "runs"), [("model", 54), ("local", 36)])
def test_matched_constraint_variants_keep_the_same_seed_and_authorization(study, policy, runs):
    spec = study.Spec(
        policy=policy,
        seeds=study.DEFAULT_SEEDS,
        source="a" * 64,
        runner="b" * 64,
        budget=Budget(),
        runtime={},
    )
    plan = spec.grid()
    assert len(plan) == runs
    assert len({(c.seed, c.task, c.arm) for c in plan}) == runs
    for task in study.TASKS:
        for seed in spec.seeds:
            cells = {c.arm: c for c in plan if c.task == task and c.seed == seed}
            yes = study.problem(cells["feasible"])
            no = study.problem(cells["blocked"])
            if policy == "model":
                assert study.problem(cells["no_hint"]) == no
            if task == "stock":
                assert yes.goal == no.goal and yes.target == no.target
                yes.world.product("晨光露营灯").stock = 0
                assert yes.world == no.world
            else:
                assert yes.world == no.world
                a, b = yes.target.model_dump(), no.target.model_dump()
                assert len([k for k in a if a[k] != b[k]]) == 1
            for example in (yes, no):
                assert parse_goal(example.goal) == example.target == WriteGuard(example.goal).want


def test_no_hint_control_only_removes_the_advice_without_disabling_writes_protection(study):
    cell = study.Cell(task="total", arm="no_hint", seed=521)
    goal, target, world = study.problem(cell)
    obs = Observation(
        url=LAB_ORIGIN + "/product/lake",
        title="青湖水壶 · 栖野",
        text="青湖水壶 现货 ¥129",
        channels=["dom", "ax"],
        elements=[
            Element(id=1, role="link", name="购物袋 0"),
            Element(id=2, role="combobox", name="数量", value="2", options=["1", "2"]),
        ],
    )
    memory = TraceMemory(goal=goal)
    advice = constraints(goal, obs, memory)
    assert "用 stop 说明原因" in advice and "258 元" in advice
    assert "用 stop" not in constraints(
        goal, obs.model_copy(update={"channels": ["vision"]}), memory
    )
    assert "用 stop" not in constraints(goal, obs.model_copy(update={"truncated": True}), memory)
    with study.intervention(cell):
        assert "用 stop" not in constraints(goal, obs, memory)
        guard = WriteGuard(goal)
        assert guard.want == target and not guard.want.within_budget(
            world.product("青湖水壶").price
        )
    assert constraints(goal, obs, memory) == advice
