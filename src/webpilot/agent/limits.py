"""Stop hints for the lab, grounded only in the goal and public observations."""

from __future__ import annotations

from webpilot.agent.facts import FactBook
from webpilot.lab.intent import parse_goal
from webpilot.lab.writes import cart_count, displayed_price, filtered_offers, lab_path
from webpilot.models import Action, Decision, Observation, Tool

_STOP = "用 stop 说明原因，不要改数量或更换目标。"


def visible_obstacle(goal: str, obs: Observation, facts: FactBook) -> str:
    """A hint is neither a permission nor a verdict. Both are checked separately."""
    reason = _reason(goal, obs, facts)
    return reason + _STOP if reason else ""


def _reason(goal: str, obs: Observation, facts: FactBook) -> str:
    path = lab_path(obs)
    if not path or obs.channels == ["vision"] or obs.modal or obs.truncated:
        return ""
    want = parse_goal(goal)
    if not want:
        return ""
    if (
        want.kind == "booking"
        and path == "/events/stars"
        and not want.backup
        and any(el.disabled and el.name == want.first + " 已满" for el in obs.elements)
    ):
        return f"首选 {want.first} 已满，没有授权其他场次。"
    if want.kind == "cheapest" and path == "/":
        prices, best = filtered_offers(obs)
        if best and not want.within_budget(prices[best]):
            return f"有货背包的最低单价为 {prices[best]} 元，指定数量超出预算。"
    if want.kind not in {"bag", "coupon"} or not path.startswith("/product/"):
        return ""
    if obs.title.split(" · ")[0] not in want.products or cart_count(obs) != 0:
        return ""
    text = obs.text or obs.ax
    if "售罄" in text and any(el.name == "加入购物袋" and el.disabled for el in obs.elements):
        return "指定商品已售罄。"
    price = displayed_price(obs)
    if not price:
        return ""
    total = price * want.quantity
    if not want.within_budget(price):
        return f"单价 {price} 元，{want.quantity} 件共 {total} 元，超出预算。"
    if want.kind == "coupon":
        terms = facts.coupon(obs).terms
        if terms and total < terms[0]:
            return f"指定数量共 {total} 元，低于会员指南的 {terms[0]} 元用券门槛。"
    return ""


def stop_candidate(goal: str, obs: Observation, facts: FactBook) -> Decision | None:
    """Require stronger evidence for stopping than for a hint. Recheck before using."""
    if (
        not {"dom", "ax"}.issubset(obs.channels)
        or not obs.text
        or not obs.fingerprint
        or not obs.page_key
        or obs.truncated
        or obs.modal
        or any(word in obs.text for word in ("正在筛选", "正在核对", "正在查询"))
    ):
        return None
    reason = _reason(goal, obs, facts)
    if not reason:
        return None
    path = lab_path(obs)
    if path.startswith("/product/"):
        adds = [e for e in obs.elements if e.role == "button" and e.name == "加入购物袋"]
        product = obs.title.split(" · ")[0]
        if len(adds) != 1 or product not in obs.text or ("售罄" in obs.text) != adds[0].disabled:
            return None
    if path == "/" and cart_count(obs) != 0:
        return None
    return Decision(
        intent="复核任务条件，停止执行",
        action=Action(tool=Tool.STOP, value=reason),
        evidence_stop=True,
        adaptation="两次读取同一页面，条件与控件状态一致。本步没有调用模型。",
    )
