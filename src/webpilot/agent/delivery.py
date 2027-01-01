"""Read a single returned shipment from the same page the agent can see."""

from __future__ import annotations

import re

from webpilot.lab.delivery import LABELS
from webpilot.lab.intent import Intent, mentions_order, parse_goal
from webpilot.lab.writes import lab_path
from webpilot.models import Element, Observation

_VALUE = {
    "state": r"派送中|运输中|待取件",
    "date": r"(?:[1-9]|1[0-2])\s*月\s*(?:[1-9]|[12]\d|3[01])\s*日",
    "pickup": r"[0-9]{6}",
}


def _read(want: Intent, text: str) -> str:
    lines = [re.sub(r"^(?:heading|paragraph): ", "", ln.strip()) for ln in text.splitlines()]
    if lines.count("物流回执") != 1 or len(re.findall(r"QY-\d+", text, re.I)) != 1:
        return ""
    records = lines[lines.index("物流回执") + 1 :]
    if records and records[-1].startswith("栖野户外 · 模拟商城"):
        records.pop()
    if len(records) != 1 + 2 * len(want.delivery) or records[0] != "订单编号 " + want.order:
        return ""
    fields: list[str] = []
    for idx, key in enumerate(want.delivery):
        name, value = records[1 + idx * 2 : 3 + idx * 2]
        if name != LABELS[key] or lines.count(name) != 1 or not re.fullmatch(_VALUE[key], value):
            return ""
        fields.append(f"{name} {value}")
    return f"{want.order} " + "，".join(fields) + "。"


def delivery_answer(want: Intent, obs: Observation) -> str:
    if (
        want.kind != "order"
        or lab_path(obs) != "/orders"
        or obs.modal
        or obs.truncated
        or [el.value.strip().upper() for el in obs.elements if el.role == "textbox"] != [want.order]
    ):
        return ""
    answers = [
        _read(want, content)
        for name, content in (("dom", obs.text), ("ax", obs.ax))
        if name in obs.channels
    ]
    return answers[0] if answers and len(set(answers)) == 1 else ""


def _unique(obs: Observation, role: str, name: str) -> Element | None:
    hits = [el for el in obs.elements if el.role == role and el.name == name]
    if len(hits) == 1:
        el = hits[0]
        if el.visible and not (el.disabled or el.sensitive or el.center_covered):
            return el
    return None


def delivery_hint(goal: str, obs: Observation) -> str:
    path = lab_path(obs)
    if (
        not path
        or obs.modal
        or obs.truncated
        or not {"dom", "ax"}.intersection(obs.channels)
        or not mentions_order(goal)
    ):
        return ""
    want = parse_goal(goal)
    if not want or want.kind != "order":
        return ""
    scope = "只查此订单的" + "、".join(LABELS[k] for k in want.delivery) + "。"
    if path != "/orders":
        if link := _unique(obs, "link", "订单查询"):
            return scope + f"用 click 打开 [{link.id}] 订单查询，value 留空。"
        return scope
    if answer := delivery_answer(want, obs):
        return scope + f"已核对编号。用 finish 只报告可见回执，value 写「{answer}」。"
    if any(s in obs.text + obs.ax for s in ("未找到该订单", "查询失败", "物流回执")):
        return scope + "没有可核对的完整回执。用 stop 说明情况，不要换编号。"
    if field := _unique(obs, "textbox", "订单编号"):
        if field.value.strip().upper() != want.order:
            return scope + f"用 fill 在 [{field.id}] 订单编号填写 {want.order}。"
        if button := _unique(obs, "button", "查询物流"):
            return scope + f"编号已填，用 click 点击 [{button.id}] 查询物流，value 留空。"
    return scope
