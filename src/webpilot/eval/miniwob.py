"""MiniWoB++ subset, typed BrowserGym action translation and a simple baseline."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from webpilot.agent.context import Turn
from webpilot.models import Action, Decision, Element, Observation, Tool, Usage

TASKS = (
    "click-test",
    "click-test-2",
    "click-button",
    "click-button-sequence",
    "click-link",
    "enter-text",
    "choose-list",
    "click-checkboxes",
)
REVISION = "7fd85d71a4b60325c6585396ec4f48377d049838"
FIXTURE_SHA256 = "bcaae054aace49a97d57caaafaa2c57d0fd1d3f5a1d9ab87c0912b483e5cd74b"
FIXTURE_FILES = (
    *(task + ".html" for task in TASKS),
    "../common/ui_utils.js",
    "../core/core.css",
    "../core/core.js",
    "../core/d3.v3.min.js",
    "../core/jquery-ui/jquery-ui.min.css",
    "../core/jquery-ui/external/jquery/jquery.js",
    "../core/jquery-ui/jquery-ui.min.js",
)


def fixture_digest(directory: Path) -> str:
    """Identify the eight local pages and their linked JS/CSS, even with MINIWOB_URL."""
    digest = hashlib.sha256()
    for name in FIXTURE_FILES:
        file = directory / name
        if not file.is_file():
            raise ValueError(f"MiniWoB++ 缺少 {name}，请重新运行 ./scripts/setup-miniwob.sh")
        digest.update(name.encode())
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def translate(action: Action, obs: Observation) -> str:
    """Build a single strict high-level action. Never accept model-generated code."""
    if action.tool == Tool.WAIT:
        return "noop(300)"
    if action.tool == Tool.SCROLL:
        if action.target is not None:
            raise ValueError("BrowserGym 仅支持滚动整个视口")
        return f"scroll(0, {180 if action.value == 'down' else -180})"
    el = obs.element(action.target)
    if not el or not re.fullmatch(r"[A-Za-z0-9]{1,16}", el.ref) or el.disabled or el.sensitive:
        raise ValueError("无效的 BrowserGym 元素引用")
    target = repr(el.ref)
    if action.tool == Tool.CHECK and el.role in {"checkbox", "radio"}:
        return "noop(0)" if el.checked == (action.value != "false") else f"click({target})"
    if action.tool == Tool.CLICK:
        return f"click({target})"
    if action.tool == Tool.HOVER:
        return f"hover({target})"
    if action.tool == Tool.PRESS:
        return f"press({target}, {action.value!r})"
    if action.tool == Tool.FILL and el.role in {"textbox", "searchbox"}:
        return f"fill({target}, {action.value!r})"
    if action.tool == Tool.SELECT and action.value in el.options:
        return f"select_option({target}, {action.value!r})"
    raise ValueError("该动作与当前控件不匹配")


class MiniwobPlanner:
    """English lexical rules for a named subset, with no access to Gym reward internals."""

    def __init__(self) -> None:
        self.usage = Usage()

    async def decide(self, turn: Turn) -> Decision:
        goal = turn.goal
        choices = [e for e in turn.obs.elements if not e.disabled]

        def move(el: Element, tool: Tool = Tool.CLICK, value: str = "") -> Decision:
            return Decision(
                plan=["识别目标控件", "执行操作并检查环境奖励"] if not turn.memory.plan else [],
                intent=f"{tool.value} {el.name or el.role}",
                action=Action(tool=tool, target=el.id, value=value),
            )

        def submit() -> Decision:
            return move(next(e for e in choices if e.role == "button" and e.name == "Submit"))

        try:
            if turn.obs.channels == ["vision"]:
                raise ValueError("本地基线需要结构化控件")
            if match := re.search(r'^Enter "(.+)" into the text field', goal):
                field = next(e for e in choices if e.role == "textbox")
                return submit() if field.value == match[1] else move(field, Tool.FILL, match[1])
            if match := re.match(r"^Select (.+) from the list and click Submit", goal):
                select = next(e for e in choices if e.role == "combobox")
                return submit() if select.value == match[1] else move(select, Tool.SELECT, match[1])
            if match := re.match(r"^Select (.+) and click Submit", goal):
                names = {label.strip() for label in match[1].split(",")} - {"nothing"}
                for e in choices:
                    if e.role == "checkbox" and e.name in names and not e.checked:
                        return move(e, Tool.CHECK, "true")
                return submit()
            if goal == "Click the button.":
                buttons = [e for e in choices if e.role == "button"]
                if len(buttons) == 1:
                    return move(buttons[0])
            if named := re.findall(r"button ([A-Z]+)\b", goal):
                successes = sum(r.ok for r in turn.memory.recent)
                label = named[min(successes, len(named) - 1)]
                return move(next(e for e in choices if e.role == "button" and e.name == label))
            if quoted := re.search(r'"(.+?)"', goal):
                return move(next(e for e in choices if e.name == quoted[1]))
        except (StopIteration, ValueError):
            pass
        return Decision(
            intent="未找到可靠的目标",
            action=Action(tool=Tool.STOP, value="规则无法解析该任务或缺少所需控件"),
        )
