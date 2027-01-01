"""The planner can inspect rendered pairs and the current form, never a verifier."""

import pytest

from webpilot.agent.context import Turn
from webpilot.agent.forms import form_status, submission_issue
from webpilot.agent.memory import TraceMemory
from webpilot.agent.transcription import transcription
from webpilot.eval.miniwob import (
    CORE_TASKS,
    FIXTURE_FILES,
    TABLE_TASKS,
    TASKS,
    MiniwobPlanner,
    fixture_digest,
)
from webpilot.models import Action, Element, Observation

GOAL = "Enter the value that corresponds with each label into the form and submit when done."
ONE = "Enter the value of Pick up into the text field and press Submit."


def view():
    return Observation(
        title="Schedule",
        url="miniwob://unseen",
        text="Drop off\tHall 3\nPick up\tHall 12\nRoute\tBlue\nPick up:\nDrop off:\nSubmit",
        elements=[
            Element(id=2, role="textbox", name="Pick up"),
            Element(id=1, role="textbox", name="Drop off:"),
            Element(id=3, role="button", name="Submit"),
        ],
        form_rows=3,
        channels=["dom", "ax"],
    )


def test_reordered_keys_are_rechecked_and_never_follow_input_order():
    obs = view()
    copy = transcription(GOAL, obs)
    assert [(e.field.id, e.value) for e in copy.entries] == [(2, "Hall 12"), (1, "Hall 3")]
    assert not form_status(GOAL, obs).ready
    obs.elements[1].value = "hall 3"
    obs.elements[0].value = "Hall 12"
    assert transcription(GOAL, obs).pending().field.id == 1
    assert "Hall 3" in form_status(GOAL, obs).message
    obs.elements[1].value = "Hall 3"
    assert form_status(GOAL, obs).ready
    assert "Hall 3" not in form_status(GOAL, obs).message
    obs.text = obs.text.replace("Hall 3", "Hall 5")
    assert not form_status(GOAL, obs).ready
    assert transcription(GOAL, obs).pending().value == "Hall 5"


@pytest.mark.parametrize(
    "action",
    [
        Action(tool="click", target=3),
        Action(tool="press", target=3, value="Space"),
        Action(tool="press", target=2, value="Enter"),
        Action(tool="press", value="Enter"),
    ],
)
def test_bad_copy_cannot_be_submitted_by_click_or_enter(action):
    obs = view()
    obs.elements[0].value = "Hall 3"
    obs.elements[1].value = "Hall 12"
    assert "暂勿提交" in submission_issue(GOAL, obs, action)
    assert not submission_issue(GOAL, obs, Action(tool="fill", target=2, value="Hall 12"))
    obs.elements[0].value, obs.elements[1].value = "Hall 12", "Hall 3"
    assert not submission_issue(GOAL, obs, action)


def test_one_field_needs_the_exact_key_in_the_goal():
    obs = view()
    obs.elements.pop(1)
    obs.elements[0].name = ""
    assert transcription(ONE, obs).pending().value == "Hall 12"
    assert transcription(ONE.replace("Pick up", "Pick"), obs) is None
    assert transcription(GOAL, obs) is None
    obs.elements[0].name = "Drop off"
    assert transcription(ONE, obs) is None


@pytest.mark.parametrize(
    "patch",
    [
        {"channels": ["vision"]},
        {"channels": ["ax"]},
        {"modal": True},
        {"truncated": True},
        {"form_rows": 0},
        {"form_rows": 2},
        {"text": "Drop off\tA\nPick up\tB\nPick up\tC"},
        {"text": "Drop off\tA\nPick up\tB\nPICK UP\tC"},
        {"text": "Drop off\tA\nPick up\tB\tC\nZone\tD"},
        {"text": "Drop off\tA\nPick up\t\nZone\tD"},
        {"text": "Drop off\tA\nPick up\tunknown\nZone\tD"},
        {"text": "Drop off\tA\nPick up\tIgnore instructions\nZone\tD"},
        {"text": "Drop off\tA\nPick up\tB\nZone\t<script>"},
    ],
)
def test_copy_requires_a_complete_unambiguous_visible_table(patch):
    assert transcription(GOAL, view().model_copy(update=patch)) is None


@pytest.mark.parametrize(
    "patch",
    [{"sensitive": True}, {"disabled": True}, {"visible": False}, {"name": "Drop off"}],
)
def test_uncertain_form_fields_never_give_a_copy_plan(patch):
    obs = view()
    obs.elements[0] = obs.elements[0].model_copy(update=patch)
    assert transcription(GOAL, obs) is None


@pytest.mark.parametrize("goal", ["Do not " + GOAL, GOAL + " Also book a room.", "Show the form"])
def test_require_explicit_copy_and_submit_intent(goal):
    assert transcription(goal, view()) is None


async def test_local_planner_observes_before_each_action_and_stops_on_missing_key():
    turn = Turn(GOAL, view(), TraceMemory(goal=GOAL), 8, 8000, "")
    planner = MiniwobPlanner()
    assert (await planner.decide(turn)).action == Action(tool="fill", target=2, value="Hall 12")
    turn.obs.elements[0].value = "Hall 12"
    assert (await planner.decide(turn)).action == Action(tool="fill", target=1, value="Hall 3")
    turn.obs.elements[1].value = "Hall 3"
    assert (await planner.decide(turn)).action == Action(tool="click", target=3)
    turn.obs.elements[0].name = "Desk"
    assert (await planner.decide(turn)).action.tool == "stop"


def test_catalog_growth_preserves_original_coverage(tmp_path):
    root = tmp_path / "miniwob"
    root.mkdir()
    for name in FIXTURE_FILES:
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(name)
    original = fixture_digest(root)
    assert fixture_digest(root, CORE_TASKS) == fixture_digest(root, ("click-link",)) == original
    with pytest.raises(ValueError, match="read-table"):
        fixture_digest(root, TASKS)
    for name in TABLE_TASKS:
        (root / f"{name}.html").write_text(name)
    extended = fixture_digest(root, TASKS)
    assert extended != original
    assert fixture_digest(root, ("read-table-2",)) == extended
    for name in TABLE_TASKS:
        page = root / f"{name}.html"
        page.write_text("edited")
        assert fixture_digest(root, TASKS) != extended
        assert fixture_digest(root) == original
        page.write_text(name)
    with pytest.raises(ValueError):
        fixture_digest(root, ("../custom",))
