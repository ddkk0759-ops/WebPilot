"""Read-back checks for explicit user-specified form values before a submit.

These checks use the current public observation and the user's instruction.
They do not choose an action, read evaluator state or depend on environment ids.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from webpilot.agent.rows import match_row
from webpilot.agent.transcription import transcription
from webpilot.browser.vision import requested_color, selected_color
from webpilot.models import Action, Decision, Element, Observation, Tool

SUBMIT = re.compile(r"^(?:submit(?: form)?|提交(?:表单)?|确认提交)$", re.I)
FORM_TASK = re.compile(r"\bsubmit\b|提交", re.I)
INPUT = re.compile(
    r"""(?:\b(?:enter|type|input|fill(?: in)?)\b|输入|填入|填写)\s*["“「']([^"”」'\n]{1,150})["”」']""",
    re.I,
)
_NO_SUBMIT = re.compile(
    r"(?:不要|暂不|先不|请勿|禁止|不能|不可|不得|别|无需|不用|不必|不)\s*(?:点击|按下)?\s*(?:确认)?提交"
    r"|\b(?:do\s+not|don['’]t|never|without)\s+(?:(?:click|press)(?:ing)?\s+)?submit(?:ting)?\b",
    re.I,
)
CHOICE = re.compile(r"\b(?:select|choose|check|pick)\b|选择|选中|勾选", re.I)
NEGATED = re.compile(
    r"\b(?:not|except|avoid|don't|never|unless|exclude)\b|不要|排除|禁止|除了|取消", re.I
)
BAG = re.compile(r"^(?:加入购物[车袋]|加购|add to (?:cart|bag))$", re.I)
QUANTITY = re.compile(r"(?<![\d.−第-])([1-9]\d?)\s*件")
_CLICK_LABEL = re.compile(
    r"""(?:(?:please\s+)?click(?:\s+on)?\s+(?:the\s+)?|(?:请)?点击\s*)"""
    r"""(?:“([^”\n]{1,100})”|"([^"\n]{1,100})"|「([^」\n]{1,100})」|'([^'\n]{1,100})')"""
    r"""\s*(button|link|按钮|链接)[.。!！]?\s*""",
    re.I,
)


def case_conflict(goal: str, obs: Observation) -> tuple[Element, ...]:
    """Only an explicit, single quoted label distinguishes case-only alternatives."""
    if obs.channels == ["vision"] or obs.truncated or obs.modal:
        return ()
    match = _CLICK_LABEL.fullmatch(goal.strip())
    if not match:
        return ()
    label = next(text for text in match.groups()[:-1] if text)
    role = "button" if match[5].casefold() in {"button", "按钮"} else "link"
    group = [
        el
        for el in obs.elements
        if el.role == role and el.name.casefold() == label.casefold() and not el.sensitive
    ]
    exact = [el for el in group if el.name == label]
    if len(exact) != 1 or len(group) < 2:
        return ()
    return (exact[0], *(el for el in group if el.name != label))


def keyboard_activation(decision: Decision, obs: Observation) -> Decision:
    """Activate the same partially visible native button in the isolated Gym environment."""
    action = decision.action
    el = obs.element(action.target)
    if (
        action.tool != Tool.CLICK
        or not obs.url.startswith("miniwob://")
        or "dom" not in obs.channels
        or obs.modal
        or not el
        or not el.center_covered
        or el.role != "button"
        or not el.visible
        or el.disabled
        or el.sensitive
    ):
        return decision
    message = "按钮中心被同组按钮遮挡，仍有可见区域。将 click 改为在原按钮上按 Enter"
    return decision.model_copy(
        update={
            "action": Action(tool=Tool.PRESS, target=el.id, value="Enter"),
            "adaptation": "、".join(filter(None, (decision.adaptation, message))),
        }
    )


@dataclass(frozen=True, slots=True)
class Readiness:
    ready: bool
    message: str


def _mentions(label: str, text: str) -> bool:
    if not label:
        return False
    edge = r"[A-Za-z0-9_-]"
    return bool(re.search(rf"(?<!{edge}){re.escape(label)}(?!{edge})", text, re.I))


def _submit(el: Element) -> bool:
    return bool(el.role == "button" and SUBMIT.fullmatch(el.name))


def submission_forbidden(goal: str) -> bool:
    # An instruction can name the literal value "do not submit" to type.
    return bool(_NO_SUBMIT.search(INPUT.sub(" ", goal)))


def form_status(goal: str, obs: Observation) -> Readiness | None:
    """Abstain on unknown goals, compound forms, ambiguities and vision-only turns."""
    if (
        obs.channels == ["vision"]
        or not FORM_TASK.search(goal)
        or NEGATED.search(goal)
        or submission_forbidden(goal)
    ):
        return None
    if copy := transcription(goal, obs):
        return Readiness(copy.pending() is None, copy.reminder())
    controls = [e for e in obs.elements if not e.disabled and not e.sensitive]
    if sum(_submit(e) for e in controls) != 1:
        return None
    edits = [e for e in controls if e.role in {"textbox", "searchbox"}]
    lists = [e for e in controls if e.options]
    checks = [e for e in controls if e.role in {"checkbox", "radio"}]
    if sum(bool(group) for group in (edits, lists, checks)) != 1:
        return None
    if len(edits) == 1 and len(values := INPUT.findall(goal)) == 1:
        field = edits[0]
        if field.value != values[0]:
            return Readiness(
                False, f"文本框 [{field.id}] 还未填入指定原文。先用 fill，再回读文本，暂勿提交。"
            )
        return Readiness(True, "文本框的值与用户指定的原文相同，可以提交。")
    directive = CHOICE.search(goal)
    if not directive:
        return None
    subject = re.split(
        r"\b(?:from the list|and (?:press|click|submit)|then|submit)\b|并提交|然后提交",
        goal[directive.end() :],
        maxsplit=1,
        flags=re.I,
    )[0]
    if len(lists) == 1:
        field = lists[0]
        matches = [item for item in field.options if _mentions(item, subject)]
        if len(matches) != 1:
            return None
        if field.value != matches[0]:
            return Readiness(
                False, f"下拉框 [{field.id}] 与用户要求不符。先用 select 设置，再回读，暂勿提交。"
            )
        return Readiness(True, "已回读正确的下拉选项，可以提交。")
    named = [e for e in checks if _mentions(e.name, subject)]
    if not named or len({e.name.casefold() for e in named}) != len(named):
        return None
    if any(e.checked is None for e in named):
        return None
    remaining = [e for e in named if not e.checked]
    if remaining:
        return Readiness(
            False,
            f"用户点名的选项中还有 {len(remaining)} 项未选中，先逐项用 check 勾选，暂勿提交。",
        )
    return Readiness(True, "用户点名的选项已勾选，核对其余选项后再提交。")


def submission_issue(goal: str, obs: Observation, action: Action) -> str:
    """Block mismatched activations without silently choosing a different control."""
    if obs.channels == ["vision"] or action.tool not in {Tool.CLICK, Tool.PRESS}:
        return ""
    if action.tool == Tool.PRESS and action.value not in {"Enter", "Space"}:
        return ""
    el = obs.element(action.target)
    if submission_forbidden(goal):
        implicit = (
            action.tool == Tool.PRESS
            and action.value == "Enter"
            and (action.target is None or (el and el.role in {"textbox", "searchbox"}))
            and any(_submit(control) for control in obs.elements)
        )
        if implicit or (el and _submit(el)):
            return "指令明确要求不提交。请核对已填写的内容，保留表单。"
    if el and (row := match_row(goal, obs)) and el.id in row.others:
        return "已拦截其他行的同名入口。" + row.reminder()
    names = case_conflict(goal, obs)
    if names and el in names[1:]:
        return "所选控件与指令引号中的大小写不符，同页有完全匹配的标签。请重新核对。"
    if el and _submit(el):
        state = form_status(goal, obs)
        return state.message if state and not state.ready else ""
    if (
        action.tool == Tool.PRESS
        and action.value == "Enter"
        and (not el or el.role == "textbox")
        and (copy := transcription(goal, obs))
        and copy.pending()
    ):
        return copy.reminder()
    if not el or el.role != "button" or not BAG.fullmatch(el.name) or NEGATED.search(goal):
        return ""
    wanted = requested_color(goal)
    current = selected_color(obs.text or obs.ax)
    if wanted and current and current != wanted:
        return "已选颜色与要求不同，已拦截加购。更正规格后再提交。"
    quantities = set(QUANTITY.findall(goal))
    selectors = [e for e in obs.elements if e.options and e.name in {"数量", "Quantity"}]
    if (
        len(quantities) == 1
        and len(selectors) == 1
        and selectors[0].value
        and quantities.intersection(selectors[0].options)
        and selectors[0].value not in quantities
    ):
        return "当前数量与用户指令不一致，已拦截加购。请先调整数量并回读。"
    return ""
