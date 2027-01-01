"""MiniWoB++ subset, typed BrowserGym action translation and a simple baseline."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from webpilot.agent.context import Turn
from webpilot.agent.transcription import transcription
from webpilot.models import Action, Decision, Element, Observation, Tool, Usage

CORE_TASKS = (
    "click-test",
    "click-test-2",
    "click-button",
    "click-button-sequence",
    "click-link",
    "enter-text",
    "choose-list",
    "click-checkboxes",
)
TABLE_TASKS = ("read-table", "read-table-2")
# Preserve the original ten-task default and its fixture identity. The panel
# tasks are opt-in for gym / bench and use a separate, expanded file manifest.
TASKS = CORE_TASKS + TABLE_TASKS
PANEL_TASKS = (
    "click-tab-2",
    "click-collapsible-2-nodelay",
    "click-tab-2-hard",
    "click-collapsible-2",
)
BENCH_TASKS = TASKS + PANEL_TASKS
REVISION = "7fd85d71a4b60325c6585396ec4f48377d049838"
# Keep the exact eight-task identity used by earlier published studies.
FIXTURE_SHA256 = "bcaae054aace49a97d57caaafaa2c57d0fd1d3f5a1d9ab87c0912b483e5cd74b"
CATALOG_SHA256 = "d8201cbb332bc1258e242257733b5d4b9d98daa59a64d07a917d79c98e9f90f4"
PANELS_SHA256 = "a921c05fb4421bafe69d5e692d32cce950b8ddbca40d0df2f51a408109ea13f2"
_COMMON = (
    "../common/ui_utils.js",
    "../core/core.css",
    "../core/core.js",
    "../core/d3.v3.min.js",
    "../core/jquery-ui/jquery-ui.min.css",
    "../core/jquery-ui/external/jquery/jquery.js",
    "../core/jquery-ui/jquery-ui.min.js",
)
FIXTURE_FILES = (*(task + ".html" for task in CORE_TASKS), *_COMMON)
_CATALOG_FILES = (*(task + ".html" for task in TASKS), *_COMMON)
PANEL_FILES = (
    *(task + ".html" for task in BENCH_TASKS),
    *_COMMON,
    "../core/jquery-ui-hacks.js",
    *(
        f"../core/jquery-ui/images/ui-icons_{color}_256x240.png"
        for color in ("444444", "555555", "777620", "777777", "cc0000", "ffffff")
    ),
)


def expected_digest(cases: tuple[str, ...]) -> str:
    if not cases or not set(cases).issubset(BENCH_TASKS):
        raise ValueError("不支持的 MiniWoB++ 任务列表")
    if set(PANEL_TASKS).intersection(cases):
        return PANELS_SHA256
    return CATALOG_SHA256 if set(TABLE_TASKS).intersection(cases) else FIXTURE_SHA256


def fixture_digest(directory: Path, cases: tuple[str, ...] = CORE_TASKS) -> str:
    """Fingerprint the required catalog, never a user-supplied path from a task name."""
    files = {
        FIXTURE_SHA256: FIXTURE_FILES,
        CATALOG_SHA256: _CATALOG_FILES,
        PANELS_SHA256: PANEL_FILES,
    }[expected_digest(cases)]
    digest = hashlib.sha256()
    for name in files:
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
            if choice := turn.memory.panels.choose(goal, turn.obs):
                if choice.target:
                    return move(choice.target)
                return Decision(
                    intent="没有唯一的匹配链接",
                    action=Action(tool=Tool.STOP, value=choice.message),
                )
            if copy := transcription(goal, turn.obs):
                if entry := copy.pending():
                    return move(entry.field, Tool.FILL, entry.value)
                return move(copy.submit)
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
