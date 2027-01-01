import pytest

from webpilot.agent.context import make_context
from webpilot.agent.forms import case_conflict, form_status, keyboard_activation, submission_issue
from webpilot.agent.memory import TraceMemory
from webpilot.models import Action, Decision, Element, Observation, Outcome


def page(*controls):
    return Observation(
        url="https://any.invalid/",
        title="Form",
        channels=["dom", "ax"],
        elements=[*controls, Element(id=9, role="button", name="Submit")],
    )


SUBMIT = Action(tool="click", target=9)


@pytest.mark.parametrize(
    "goal",
    [
        'Enter "Maple" in the field, but do not submit.',
        'Enter "Maple" without submitting.',
        'Type "Maple". Don’t press Submit.',
        "填写“Maple”，先不要提交。",
        "输入“Maple”，暂不提交。",
        "请填写“Maple”，请勿点击提交。",
    ],
)
def test_explicit_no_submit_applies_after_a_successful_fill_and_on_enter(goal):
    obs = page(
        Element(id=1, role="textbox", name="姓名", value="Maple"),
        Element(id=2, role="button", name="Help"),
    )
    assert not form_status(goal, obs)
    for a in (
        SUBMIT,
        Action(tool="press", target=9, value="Space"),
        Action(tool="press", target=1, value="Enter"),
        Action(tool="press", value="Enter"),
    ):
        assert "不提交" in submission_issue(goal, obs, a)
    for a in (
        Action(tool="click", target=1),
        Action(tool="click", target=2),
        Action(tool="press", target=1, value="Tab"),
        Action(tool="fill", target=1, value="Maple"),
    ):
        assert not submission_issue(goal, obs, a)


def test_no_submit_as_literal_data_does_not_turn_into_an_instruction():
    obs = page(Element(id=1, role="textbox", name="Note", value="do not submit"))
    assert not submission_issue('Enter "do not submit" and press Submit.', obs, SUBMIT)
    obs.elements[0].value = "不要提交"
    assert not submission_issue("填写“不要提交”，然后点击提交。", obs, SUBMIT)


@pytest.mark.parametrize(
    "goal", ['Click on the "open" button.', "请点击「open」按钮。", "Please click 'open' button!"]
)
def test_exact_letter_case_is_checked_before_activating_a_lookalike(goal):
    upper = Element(id=1, name="Open", role="button")
    lower = Element(id=2, name="open", role="button")
    obs = page(upper, lower)
    assert case_conflict(goal, obs) == (lower, upper)
    assert "大小写" in submission_issue(goal, obs, Action(tool="click", target=1))
    assert "大小写" in submission_issue(goal, obs, Action(tool="press", target=1, value="Enter"))
    assert not submission_issue(goal, obs, Action(tool="click", target=2))
    assert not submission_issue(goal, obs, Action(tool="press", target=1, value="Tab"))
    assert not case_conflict(goal, page(upper))
    assert not case_conflict(goal, page(upper, lower, lower.model_copy(update={"id": 3})))
    assert not case_conflict(goal + " Then go back.", obs)
    assert not case_conflict("Don't " + goal, obs)
    assert not case_conflict(goal, obs.model_copy(update={"channels": ["vision"]}))


def test_partial_occlusion_activation_is_limited_to_visible_gym_buttons():
    el = Element(id=1, name="Next", role="button", center_covered=True)
    obs = page(el)
    click = Decision(intent="翻页", action=Action(tool="click", target=1))
    assert keyboard_activation(click, obs) is click
    obs.url = "miniwob://demo"
    fixed = keyboard_activation(click, obs)
    assert fixed.action == Action(tool="press", target=1, value="Enter")
    assert click.action.tool == "click" and not click.adaptation
    assert keyboard_activation(fixed, obs) is fixed
    for change in ({"visible": False}, {"role": "link"}, {"disabled": True}, {"sensitive": True}):
        blocked = obs.model_copy(update={"elements": [el.model_copy(update=change)]})
        assert keyboard_activation(click, blocked) is click
    for channels in (["ax"], ["vision"]):
        assert keyboard_activation(click, obs.model_copy(update={"channels": channels})) is click


@pytest.mark.parametrize(
    "goal",
    [
        'Enter "Tara" in the text box then press Submit.',
        "输入「Tara」并提交。",
        "Type 'Tara' and submit.",
    ],
)
def test_read_back_text_before_submission(goal):
    field = Element(id=1, role="textbox")
    obs = page(field)
    assert "fill" in submission_issue(goal, obs, SUBMIT)
    assert submission_issue(goal, obs, Action(tool="press", target=9, value="Enter"))
    assert not submission_issue(goal, obs, Action(tool="press", target=9, value="Tab"))
    assert not submission_issue(goal, obs, Action(tool="fill", target=1, value="Tara"))
    assert "暂勿提交" in make_context(goal, obs, TraceMemory(), 6000, 16)
    field.value = "tara"
    assert submission_issue(goal, obs, SUBMIT)
    field.value = "Tara"
    assert form_status(goal, obs).ready and not submission_issue(goal, obs, SUBMIT)


def test_select_and_check_require_public_unambiguous_names():
    select = Element(id=1, role="combobox", options=["New York", "Boston"], value="Boston")
    obs = page(select)
    task = "Select New York from the list and click Submit."
    assert "select" in submission_issue(task, obs, SUBMIT)
    select.value = "New York"
    assert not submission_issue(task, obs, SUBMIT)
    for variant in ["Choose York", "Select Boston or New York", "Do not select Boston"]:
        assert form_status(variant + " and submit", obs) is None

    checks = [
        Element(id=i, role="checkbox", name=key, checked=False)
        for i, key in enumerate(("five", "e", "red"), 1)
    ]
    task = "Select five, red and click Submit."
    obs = page(*checks)
    checks[0].value = "on"
    context = make_context(task, obs, TraceMemory(), 6200, 9)
    assert "未选中" in context and "值='on'" not in context
    assert "2 项" in submission_issue(task, obs, SUBMIT)
    checks[0].checked = True
    assert "1 项" in submission_issue(task, obs, SUBMIT)
    checks[2].checked = True
    assert not submission_issue(task, obs, SUBMIT)
    assert not form_status(task, page(*checks, checks[0]))
    assert not form_status(task, page(*checks, select))


def test_preconditions_do_not_consult_hidden_channels_or_ambiguous_fields():
    task = 'Type "W" and submit'
    field = Element(id=1, role="textbox")
    obs = page(field)
    obs.channels = ["vision"]
    assert not submission_issue(task, obs, SUBMIT)
    assert not form_status(task, page(field, field.model_copy(update={"id": 2})))
    field.sensitive = True
    assert not form_status(task, page(field))


def test_shopping_guard_only_blocks_explicitly_conflicting_choices():
    select = Element(id=1, role="combobox", name="数量", options=["1", "2"], value="1")
    obs = page(select)
    obs.elements[-1].name = "加入购物袋"
    obs.text = "已选绿色"
    goal = "选择蓝色，将 2 件加入购物袋"
    assert "颜色" in submission_issue(goal, obs, SUBMIT)
    obs.text = "已选蓝色"
    assert "数量" in submission_issue(goal, obs, SUBMIT)
    select.value = "2"
    assert not submission_issue(goal, obs, SUBMIT)
    assert not submission_issue("加入购物袋", obs, SUBMIT)


def test_sequence_reminders_follow_executed_actions():
    goal = "Click button ALPHA, then click button BETA"
    obs = page(Element(id=1, role="button", name="ALPHA"))
    memory = TraceMemory()
    assert "第一项" in make_context(goal, obs, memory, 6200, 4)
    memory.remember(
        obs,
        Decision(action=Action(tool="click", target=1), intent="按顺序操作"),
        Outcome(ok=True, detail="已执行", changed=False),
    )
    assert "已执行 click ALPHA" in make_context(goal, obs, memory, 6200, 3)
