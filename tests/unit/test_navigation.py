import pytest
from pydantic import ValidationError

from webpilot.agent.model import parse_move
from webpilot.agent.navigation import BagReceipt
from webpilot.agent.planner import PlannerError
from webpilot.config import LAB_ORIGIN
from webpilot.eval.report import Experiment
from webpilot.models import ActionEffect, Element, Observation, Outcome, RunRequest


def product():
    return Observation(
        url=LAB_ORIGIN + "/product/dawn",
        title="晨光露营灯 · 栖野户外",
        text="晨光露营灯 ¥149",
        page_key="1:initial",
        channels=["dom", "ax"],
        elements=[Element(id=1, role="link", name="购物袋 0", href=LAB_ORIGIN + "/bag")],
    )


def request(goal="把1件晨光露营灯加入购物袋。打开购物袋，回答名称和小计。"):
    return RunRequest(goal=goal, policy="model", reuse_navigation=True)


def receipt():
    return Outcome(
        ok=True,
        detail="已确认",
        effect=ActionEffect(
            operation="bag_add",
            status="confirmed",
            before="购物袋 0 件",
            after="已加入购物袋 · 本次 1 件，合计 1 件",
        ),
    )


@pytest.mark.parametrize(
    "goal",
    [
        "把1件晨光露营灯加入购物袋。",
        "把1件晨光露营灯加入购物袋。不要打开购物袋。",
        "把1件晨光露营灯加入购物袋。等我确认后打开购物袋。",
        "把1件晨光露营灯加入购物袋。先查订单再打开购物袋。",
        "把1件晨光露营灯加入购物袋。打开购物袋后取消。",
    ],
)
def test_only_immediate_positive_navigation_is_eligible(goal):
    assert BagReceipt.capture(request(goal), product(), receipt()) is None


def test_no_receipt_no_reuse_or_replay_of_interrupted_writes():
    assert BagReceipt.capture(request(), product(), Outcome(ok=True, detail="已点击")) is None
    value = receipt()
    value.effect.interruption = "timeout"
    assert BagReceipt.capture(request(), product(), value) is None
    assert (
        BagReceipt.capture(
            request().model_copy(update={"reuse_navigation": False}), product(), receipt()
        )
        is None
    )


@pytest.mark.parametrize(
    "change", ["price", "modal", "tab", "visual", "count", "disabled", "path", "truncated"]
)
def test_one_use_proof_does_not_survive_changes(change):
    old = product()
    proof = BagReceipt.capture(request(), old, receipt())
    assert proof
    new = old.model_copy(deep=True)
    new.elements[0].name = "购物袋 1"
    new.text += " 已加入购物袋 · 本次 1 件"
    new.elements.append(Element(id=2, role="link", name="查看购物袋 →", href=LAB_ORIGIN + "/bag"))
    assert proof.propose(new).action.target == 2
    if change == "price":
        new.text = new.text.replace("149", "249")
    elif change == "modal":
        new.modal = True
    elif change == "tab":
        new.page_key = "2:initial"
    elif change == "visual":
        new.channels = ["vision"]
    elif change == "count":
        new.elements[0].name = "购物袋 2"
    elif change == "disabled":
        new.elements[1].disabled = True
    elif change == "path":
        new.elements[0].href = LAB_ORIGIN + "/checkout"
    else:
        new.truncated = True
    assert proof.propose(new) is None


def test_no_model_forgery_or_reuse_in_other_suites():
    with pytest.raises(PlannerError):
        parse_move('{"tool":"click","target":1,"intent":"导航","reused":true}')
    with pytest.raises(ValidationError):
        RunRequest(
            goal="demo", policy="model", start_url="https://example.com/", reuse_navigation=True
        )
    with pytest.raises(ValidationError):
        Experiment(suite="miniwob", policy="model", modes=["auto"], reuse_navigation=True)
    with pytest.raises(ValidationError):
        Experiment(suite="lab", policy="model", modes=["auto", "dom"], reuse_navigation=True)
    assert "reuse_navigation" not in RunRequest(goal="demo").model_dump()
    assert "stop_on_evidence" not in RunRequest(goal="demo").model_dump()
    with pytest.raises(PlannerError):
        parse_move('{"tool":"stop","value":"超预算","intent":"停止","evidence_stop":true}')
    for invalid in (
        {"start_url": "https://example.com/", "policy": "model"},
        {"scenario": "miniwob-click-test", "policy": "model"},
        {"policy": "model", "mode": "vision"},
        {"policy": "local"},
    ):
        with pytest.raises(ValidationError):
            RunRequest(goal="demo", stop_on_evidence=True, **invalid)
