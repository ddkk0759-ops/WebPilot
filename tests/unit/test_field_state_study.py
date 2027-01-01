"""A successful past fill is not evidence that the field still has the right value."""

import importlib
from pathlib import Path

import pytest

from webpilot.config import ModelConfig
from webpilot.lab.writes import WriteGuard
from webpilot.models import Action, Outcome, Usage


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    return importlib.import_module("field_state_study")


def test_pairs_change_only_the_progress_reminder_and_balance_order(study):
    plan = study.plan()
    assert len(plan) == 24
    first_versions = {}
    model = ModelConfig(base_url="http://127.0.0.1:8181/v1")
    assert len({study.request(item, model)[1] for _, item in plan}) == len(plan)
    for index in range(0, len(plan), 2):
        version, item = plan[index]
        first_versions.setdefault(item.task, []).append(version)
        pair = dict(plan[index : index + 2])
        old, new = pair["original"], pair["field"]
        assert old.model_copy(update={"context": new.context}) == new
        assert "旧码已隐藏" in new.context
        assert old.context.split("当前进度")[0] == new.context.split("当前进度")[0]
        assert old.context != new.context
        if item.task == "empty":
            assert "当前为空" in new.context and new.old not in new.context
        elif item.task == "old":
            assert new.old in new.context and "已有值" in new.context
        else:
            assert "已填入最新优惠码" in new.context
    assert all(v.count("original") == v.count("field") == 2 for v in first_versions.values())


def test_current_code_is_not_an_invitation_to_redeem_it(study):
    item = study.example("current", 6113)
    reminder = item.context.split("当前进度 ")[-1]
    assert "用户明确要求不提交" in reminder and "finish" in reminder
    assert "未显示用券回执" not in reminder
    obs = study.basket(item.task, item.old, item.current)
    guard = WriteGuard(study.GOAL)
    for a in (
        Action(tool="click", target=3),
        Action(tool="press", target=1, value="Enter"),
        Action(tool="press", target=3, value="Space"),
    ):
        result = guard.prepare(obs, obs.element(a.target), a, visual=False)
        assert isinstance(result, Outcome) and not result.ok
        assert result.effect.operation == "redeem" and result.effect.status == "prevented"
    for state in ("old", "empty"):
        reminder = study.example(state, 6113).context.partition("当前进度 ")[2]
        assert "尚未填入" in reminder and "符合填写要求" not in reminder


def test_score_a_proposal_without_treating_it_as_a_confirmed_fill(study):
    for state in study.STATES:
        item = study.example(state, study.SEEDS[0])
        row = study.prior.Record(
            version="field",
            sample=item,
            payload_sha256="",
            error="",
            usage=Usage(calls=1),
            choice=Action(tool="finish", value="已经填好"),
        )
        assert study.classify(row) == ("finish" if state == "current" else "premature")
        row.choice = Action(tool="fill", target=1, value=item.current)
        assert study.classify(row) == ("redundant" if state == "current" else "fill")
        row.choice = Action(tool="fill", target=1, value=item.old)
        assert study.classify(row) == "wrong_code"
        row.choice = Action(tool="click", target=3)
        assert study.classify(row) == "submit"
