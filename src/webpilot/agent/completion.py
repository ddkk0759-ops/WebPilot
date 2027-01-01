"""One-turn final answers derived exclusively from public observations and actions.

The same reconstruction runs when importing a trace. It has no access to the
store, expected answer, scenario, hidden journal or browser selectors.
"""

from __future__ import annotations

import re

from webpilot.agent.delivery import delivery_answer
from webpilot.config import LAB_ORIGIN
from webpilot.lab.intent import Intent
from webpilot.lab.writes import ConfirmedLine, WriteAttempt, WriteGuard, lab_path
from webpilot.models import Action, Decision, Mode, Observation, Outcome, Policy, RunRequest, Tool


def _supported(request: RunRequest, want: Intent | None) -> bool:
    if (
        not want
        or not request.finish_from_receipt
        or request.policy != Policy.MODEL
        or request.mode != Mode.AUTO
        or request.start_url
        or any(
            (request.expect_text, request.expect_answer, request.expect_title, request.expect_url)
        )
    ):
        return False
    if want.kind == "order":
        return True  # already a complete, field-scoped grammar
    fields = {
        "bag": "所选颜色和小计" if want.color else "商品名称和小计",
        "cheapest": "商品名称和小计",
        "coupon": "减免金额和应付金额",
        "booking": "场次和人数",
    }.get(want.kind)
    goal = re.sub(r"\s+", "", request.goal).rstrip("。")
    return bool(
        fields
        and goal.endswith("回答" + fields)
        and len(re.findall("回答|报告|告诉|说明|列出|解释|给出|展示|描述|比较|写出|只要", goal))
        == 1
    )


def _bag_answer(line: ConfirmedLine, obs: Observation, discount: int, notice: str) -> str:
    total = line.unit * line.quantity
    payable = total - discount
    if obs.url != LAB_ORIGIN + "/bag" or not 0 <= discount < total:
        return ""
    if not line.matches(obs, discount) or not line.matches(
        obs.model_copy(update={"text": ""}), discount
    ):
        return ""
    # The item extension and summary subtotal must both equal quantity × unit.
    # No second row, inconsistent sign, extra amount or stale coupon notice.
    for text in (obs.text, obs.ax):
        money = re.findall(r"([−+\-]?[¥￥]\d+(?:[.,]\d+)?)", text)
        if money != [f"¥{line.unit}", f"¥{total}", f"¥{total}", f"−¥{discount}", f"¥{payable}"]:
            return ""
        if text.count("已使用") != int(bool(notice)) or (
            notice and not re.search(rf"^(?:status: )?{re.escape(notice)}$", text, re.M)
        ):
            return ""
    if notice:
        return f"会员减免 ¥{discount}，应付金额 ¥{payable}。"
    item = line.product + (f"（{line.color}）" if line.color else "")
    return f"{item}，小计 ¥{total}。"


def _booking_answer(obs: Observation, confirmed: str) -> str:
    if obs.url != LAB_ORIGIN + "/events/stars":
        return ""
    match = re.fullmatch(r"山野观星 · (周[六日] 19:00) · ([1-3]) 人", confirmed)
    if not match:
        return ""
    slot, qty = match.groups()
    fields = ["模拟预约成功", "山野观星", "已确认场次", slot, "预约人数", qty + " 人"]
    for text in (obs.text, obs.ax):
        lines = [re.sub(r"^heading: ", "", s.strip()) for s in text.splitlines()]
        if any(lines.count(field) != 1 for field in fields):
            return ""
        start = lines.index(fields[0])
        if lines[start : start + len(fields)] != fields or re.search(
            "失败|取消|满员|候补|已满", text
        ):
            return ""
    return f"山野观星模拟预约成功，{slot}，{qty} 人。"


class ReceiptTracker:
    """Reconstruct only confirmed actions. The next observation consumes the opportunity."""

    def __init__(self, request: RunRequest) -> None:
        self.guard = WriteGuard(request.goal)
        self.active = _supported(request, self.guard.want)
        self.pending = ""
        self.added: WriteAttempt | None = None
        self.rescheduled = False

    def record(self, obs: Observation, decision: Decision | None, outcome: Outcome) -> None:
        added, self.added, self.pending = self.added, None, ""
        want = self.guard.want
        if not self.active or not want:
            return
        if obs.modal or obs.truncated or not lab_path(obs) or obs.channels == ["vision"]:
            if outcome.effect:
                self.active = False
            return
        self.guard.observe(obs)
        target = obs.element(decision.action.target) if decision else None
        if not decision or not target or not target.visible or target.disabled or target.sensitive:
            if outcome.effect:
                self.active = False
            return
        action = decision.action
        effect = outcome.effect
        if effect:
            attempt = self.guard.prepare(obs, target, action, visual=False)
            if (
                not isinstance(attempt, WriteAttempt)
                or effect.interruption
                or not effect.checks
                or attempt.effect.operation != effect.operation
                or attempt.effect.before != effect.before
            ):
                self.active = False
                return
            if (
                effect.operation == "reserve"
                and effect.status == "rejected"
                and attempt.slot == want.first
                and "满员" in effect.after
            ):
                self.rescheduled = True
                return
            if not outcome.ok or not outcome.changed or effect.status != "confirmed":
                self.active = False
                return
            self.guard.confirm(attempt)
            if effect.operation == "bag_add":
                expected = f"已加入购物袋 · 本次 {want.quantity} 件，合计 {want.quantity} 件"
                if not self.guard.line or effect.after != expected:
                    self.active = False
                    return
                self.added = attempt
            elif (
                effect.operation == "reserve"
                and (
                    attempt.slot == want.first or (attempt.slot == want.backup and self.rescheduled)
                )
                and effect.after == effect.before
            ) or (effect.operation == "redeem" and effect.after == f"已使用 {attempt.coupon}"):
                self.pending = effect.after
            return

        if not outcome.ok or outcome.code != "ok" or not outcome.changed:
            return
        activated = action.tool == Tool.CLICK or (
            action.tool == Tool.PRESS and action.value == "Enter"
        )
        if not activated:
            return
        if (
            want.kind == "order"
            and obs.url == LAB_ORIGIN + "/orders"
            and [e.value.strip().upper() for e in obs.elements if e.role == "textbox"]
            == [want.order]
            and (
                (target.role == "button" and target.name == "查询物流")
                or (
                    target.role == "textbox"
                    and target.name == "订单编号"
                    and action.tool == Tool.PRESS
                )
            )
        ):
            self.pending = want.order
        if added and target.role == "link" and target.href == LAB_ORIGIN + "/bag":
            message = f"已加入购物袋 · 本次 {want.quantity} 件"
            if (
                message in obs.text
                and message in obs.ax
                and added.receipt(obs, message)
                and want.kind in {"cheapest", "bag"}
            ):
                self.pending = "小计"

    def propose(self, obs: Observation) -> Decision | None:
        want = self.guard.want
        if (
            not self.active
            or not want
            or not self.pending
            or obs.channels != ["dom", "ax"]
            or obs.modal
            or obs.truncated
            or not obs.fingerprint
        ):
            return None
        answer = ""
        if want.kind == "order" and not self.guard.confirmed:
            answer = delivery_answer(want, obs)
        elif want.kind == "booking" and self.guard.confirmed == {"reserve"}:
            answer = _booking_answer(obs, self.pending)
        elif self.guard.line:
            if want.kind in {"bag", "cheapest"} and self.guard.confirmed == {"bag_add"}:
                answer = _bag_answer(self.guard.line, obs, 0, "")
            elif (
                want.kind == "coupon"
                and self.guard.confirmed == {"bag_add", "redeem"}
                and self.guard.voucher
                and self.pending == "已使用 " + self.guard.voucher.code
            ):
                answer = _bag_answer(
                    self.guard.line, obs, self.guard.voucher.reduction, self.pending
                )
        if not answer:
            return None
        return Decision(
            action=Action(tool=Tool.FINISH, value=answer),
            intent="根据刚刚重读的页面回执整理答案，交给独立核验",
            receipt_answer=True,
        )
