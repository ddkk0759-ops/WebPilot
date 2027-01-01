"""One-use read navigation, valid only for the current confirmed add-to-bag step."""

from __future__ import annotations

import re
from dataclasses import dataclass

from webpilot.browser.vision import selected_color
from webpilot.config import LAB_ORIGIN
from webpilot.lab.intent import parse_goal
from webpilot.lab.writes import cart_count, displayed_price, lab_path
from webpilot.models import Action, Decision, Mode, Observation, Outcome, Policy, RunRequest, Tool

# Require a positive, immediately following navigation instruction. A mention of
# the bag or a future conditional step alone is not authorization.
_OPEN = re.compile(
    r"加入购物袋[。；，,、\s]*(?:然后|再|并)?"
    r"(?:(?:打开|查看|进入)购物袋|在购物袋使用(?:该码|优惠码))"
)
_NEGATIVE = re.compile(r"不要|暂不|禁止|取消|无需|不必|不得|别|除非|如果|等待|暂停|确认后")


@dataclass(frozen=True, slots=True)
class BagReceipt:
    page_key: str
    title: str
    quantity: int
    count: int
    price: int
    color: str

    @classmethod
    def capture(cls, request: RunRequest, obs: Observation, outcome: Outcome) -> BagReceipt | None:
        effect = outcome.effect
        if (
            not request.reuse_navigation
            or request.policy != Policy.MODEL
            or request.mode != Mode.AUTO
            or request.start_url
            or not outcome.ok
            or not effect
            or effect.status != "confirmed"
            or effect.operation != "bag_add"
            or effect.interruption
            or not obs.page_key
            or not lab_path(obs).startswith("/product/")
            or not _OPEN.search(request.goal)
            or _NEGATIVE.search(request.goal)
        ):
            return None
        want = parse_goal(request.goal)
        count = cart_count(obs)
        price = displayed_price(obs)
        if (
            not want
            or want.kind not in {"cheapest", "bag", "coupon"}
            or count is None
            or price is None
        ):
            return None
        return cls(obs.page_key, obs.title, want.quantity, count + want.quantity, price, want.color)

    def propose(self, obs: Observation) -> Decision | None:
        if (
            obs.channels != ["dom", "ax"]
            or obs.modal
            or obs.truncated
            or self.page_key != obs.page_key
            or self.title != obs.title
            or not lab_path(obs).startswith("/product/")
            or cart_count(obs) != self.count
            or displayed_price(obs) != self.price
            or selected_color(obs.text) != self.color
            or f"已加入购物袋 · 本次 {self.quantity} 件" not in " ".join(obs.text.split())
        ):
            return None
        links = [e for e in obs.elements if e.role == "link" and "购物袋" in e.name]
        targets = [e for e in links if e.name in {"查看购物袋 →", "查看购物袋"}]
        if (
            len(targets) != 1
            or not targets[0].visible
            or any(e.href != LAB_ORIGIN + "/bag" or e.disabled or e.sensitive for e in links)
        ):
            return None
        return Decision(
            intent="按目标打开购物袋，核对已加购的商品",
            action=Action(tool=Tool.CLICK, target=targets[0].id),
            adaptation="已有加购回执，复用一次只读导航",
            reused=True,
        )
