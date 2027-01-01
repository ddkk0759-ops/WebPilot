"""Guard the demo store's business actions using only the request and public controls.

The executor must not consult the task specification, hidden catalog, storage or audit
trail. Evidence captured here is for deciding whether a retry would be safe.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

from webpilot.browser.vision import selected_color
from webpilot.config import LAB_ORIGIN
from webpilot.lab.intent import Intent, parse_goal
from webpilot.models import (
    Action,
    ActionEffect,
    Element,
    Observation,
    Outcome,
    Tool,
    WriteOperation,
)

COUPON_LABELS = {"优惠码", "输入会员优惠码"}
_RMB = r"[¥￥]\s*(\d{1,7})(?!\d|[.,，]\d|[万千百十亿角分%]|美元|港元|欧元)"


@dataclass(frozen=True, slots=True)
class Voucher:
    code: str
    minimum: int
    reduction: int

    @classmethod
    def read(cls, obs: Observation) -> Voucher | None:
        text = obs.text or obs.ax
        codes = re.findall(r"会员优惠码\s*([A-Z0-9][A-Z0-9-]{3,19})(?![A-Z0-9-])", text, re.I)
        terms = re.findall(r"满\s*(\d{1,7})\s*元减\s*(\d{1,7})\s*元", text)
        if len(codes) != 1 or len(terms) != 1 or re.search("无效|过期|失效|停用", text):
            return None
        minimum, reduction = map(int, terms[0])
        if not 0 < reduction <= minimum:
            return None
        return cls(codes[0].upper(), minimum, reduction)


def _money(text: str, field: str) -> int | None:
    # In an AX-only observation Chromium may include the semantic role.
    sign = r"[−-]\s*" if field == "会员减免" else ""
    found = re.findall(field + r"\s*(?:strong:\s*)?" + sign + _RMB, text)
    return int(found[0]) if len(found) == 1 else None


def filtered_offers(obs: Observation) -> tuple[dict[str, int], str]:
    """Only a complete filtered listing can establish the cheapest available item."""
    counts = re.findall(r"共\s*(\d{1,4})\s*件装备", obs.text or obs.ax)
    if len(counts) != 1 or obs.truncated or obs.modal or lab_path(obs) != "/":
        return {}, ""
    items: dict[str, int] = {}
    names = set()
    for el in obs.elements:
        if el.role != "link" or el.disabled:
            continue
        match = re.search(r"(有货|售罄)\s+(\S{1,50})\s+" + _RMB, el.context)
        if not match:
            continue
        if match[2] in names or int(match[3]) == 0:
            return {}, ""
        names.add(match[2])
        if match[1] == "有货":
            items[match[2]] = int(match[3])
    if not items or len(names) != int(counts[0]):
        return {}, ""
    # The field is editable before submitting. The URL records the applied
    # query even when the browser is still showing a one-product search.
    applied = parse_qsl(urlsplit(obs.url).query, keep_blank_values=True)
    category = applied == [("category", "背包")] and any(
        el.role == "button" and el.name == "背包" and el.checked for el in obs.elements
    )
    search = applied == [("q", "背包")] and any(
        el.role == "searchbox" and el.value == "背包" for el in obs.elements
    )
    filtered = (category or search) and all(n.endswith("包") for n in names)
    minimum = min(items.values())
    best = [item for item, price in items.items() if price == minimum]
    return items, best[0] if filtered and len(best) == 1 else ""


def lab_path(obs: Observation) -> str:
    return urlsplit(obs.url).path if obs.url.startswith(LAB_ORIGIN + "/") else ""


def cart_count(obs: Observation) -> int | None:
    counts = [
        int(match[1])
        for el in obs.elements
        if el.role == "link" and (match := re.fullmatch(r"购物袋\s*(\d{1,4})", el.name))
    ]
    return counts[0] if len(counts) == 1 else None


def _field(obs: Observation, name: str) -> str:
    values = [e.value for e in obs.elements if e.name == name and not e.sensitive]
    return values[0] if len(values) == 1 else ""


def displayed_price(obs: Observation) -> int | None:
    # The AX context of the new "view bag" link repeats the parent card.
    # Repeated copies of the same price agree. A second *value* is ambiguous.
    prices = {int(n) for n in re.findall(_RMB, obs.text or obs.ax)}
    return next(iter(prices)) if len(prices) == 1 else None


def _operation(path: str, el: Element, action: Action) -> WriteOperation | None:
    activate = action.tool == Tool.CLICK or (
        action.tool == Tool.PRESS and action.value in {"Enter", "Space"}
    )
    if activate and el.role == "button":
        if path.startswith("/product/") and el.name == "加入购物袋":
            return "bag_add"
        if path.startswith("/events/") and el.name == "确认模拟预约":
            return "reserve"
        if path == "/bag" and el.name == "使用":
            return "redeem"
        if path == "/bag" and el.name == "移除":
            return "bag_remove"
    if path == "/bag":
        if action.tool == Tool.PRESS and el.name in COUPON_LABELS and action.value == "Enter":
            return "redeem"
        if el.name == "数量" and (
            action.tool == Tool.SELECT
            or (action.tool == Tool.PRESS and action.value not in {"Escape", "Tab"})
        ):
            return "bag_quantity"
    return None


@dataclass(frozen=True, slots=True)
class ConfirmedLine:
    """A voucher may cover only the single line that this run just added."""

    product: str
    color: str
    unit: int
    quantity: int

    def matches(self, obs: Observation, reduction: int) -> bool:
        if obs.modal or obs.truncated or lab_path(obs) != "/bag":
            return False
        text = obs.text or obs.ax
        # AX-only readings include role names. Quantity comes from the select,
        # never from a list of options or the total count in the header.
        label = re.escape(self.product)
        variant = re.escape(self.color or "标准款")
        row = rf"^(?:heading: )?{label}\s+(?:paragraph: )?{variant}\s*·\s*单价\s*{_RMB}\s*$"
        amounts = re.findall(row, text, re.M)
        total = self.unit * self.quantity
        return (
            amounts == [str(self.unit)]
            and text.count("单价") == 1
            and cart_count(obs) == self.quantity
            and _field(obs, "数量") == str(self.quantity)
            and _money(text, "商品小计") == total
            and _money(text, "会员减免") == reduction
            and _money(text, "应付金额") == total - reduction
        )


@dataclass(slots=True)
class WriteAttempt:
    effect: ActionEffect
    path: str
    count: int | None
    quantity: str
    product: str = ""
    slot: str = ""
    coupon: str = ""
    price: int | None = None
    color: str = ""
    voucher: Voucher | None = None
    line: ConfirmedLine | None = None
    dispatched: bool = False

    def describe(self) -> str:
        """Describe a validated attempt with its observed fields, never an untrusted instruction."""
        if self.effect.operation == "reserve" and self.slot and self.quantity.isdecimal():
            return f"预约{self.product}，{self.slot}，共 {self.quantity} 人。"
        if self.effect.operation == "bag_add" and self.price and self.quantity.isdecimal():
            variant = f"（{self.color}）" if self.color else ""
            return (
                f"加购{self.product}{variant} {self.quantity} 件。"
                f"单价 {self.price} 元，本次合计 {self.price * int(self.quantity)} 元。"
            )
        if self.effect.operation == "redeem" and self.price and self.line and self.voucher:
            return (
                f"为{self.line.product}使用优惠码 {self.voucher.code}。"
                f"小计 {self.price} 元，减免 {self.voucher.reduction} 元，"
                f"应付 {self.price - self.voucher.reduction} 元。"
            )
        return ""

    def rejected(self, obs: Observation, error: str) -> bool:
        """Only a relevant, explicit refusal with unchanged counts authorizes a retry."""
        if lab_path(obs) != self.path or cart_count(obs) != self.count:
            return False
        if self.effect.operation == "reserve":
            return (
                error == "周六场次刚刚满员，请重新选择其他场次"
                and self.slot.startswith("周六")
                and any(e.disabled and e.name == self.slot + " 已满" for e in obs.elements)
            )
        if self.effect.operation == "bag_add":
            return error in {"已超出库存数量", "请先选择一个色样"}
        if self.effect.operation == "redeem" and self.line and self.line.matches(obs, 0):
            return error in {"优惠码无效，请查看会员指南", "金额未达使用门槛"}
        return False

    def receipt(self, obs: Observation, notice: str) -> str:
        """Require an action-specific result on the right page, including the intended value."""
        if lab_path(obs) != self.path:
            return ""
        op = self.effect.operation
        count = cart_count(obs)
        if op == "bag_add" and self.quantity.isdecimal() and self.count is not None:
            message = f"已加入购物袋 · 本次 {self.quantity} 件"
            if (
                notice == message
                and count == self.count + int(self.quantity)
                and obs.title.split(" · ")[0] == self.product
                and selected_color(obs.text or obs.ax) == self.color
                and displayed_price(obs) == self.price
            ):
                return f"{message}，合计 {count} 件"
        elif op == "reserve":
            fields = notice.removeprefix("✓ ").removesuffix(" ← 返回装备商店")
            fields = fields.removesuffix(" 本次预约仅在模拟站点内有效。")
            if (
                self.slot
                and self.quantity
                and fields
                == f"模拟预约成功 {self.product} 已确认场次 {self.slot} 预约人数 {self.quantity} 人"
            ):
                return f"{self.product} · {self.slot} · {self.quantity} 人"
        elif (
            op == "redeem"
            and self.voucher
            and self.line
            and notice == f"已使用 {self.voucher.code}"
            and self.line.matches(obs, self.voucher.reduction)
        ):
            return notice
        return ""


class WriteGuard:
    """Runs once per isolated session. Never infer a successful write from a click alone."""

    def __init__(self, goal: str) -> None:
        self.goal = goal
        self.want: Intent | None = parse_goal(goal)
        self.confirmed: set[WriteOperation] = set()
        self.uncertain = False
        self.voucher: Voucher | None = None
        self.offers: dict[str, int] = {}
        self.cheapest = ""
        self.initial_count: int | None = None
        self.line: ConfirmedLine | None = None

    def confirm(self, attempt: WriteAttempt) -> None:
        """Remember an item only after the add receipt was independently read."""
        op = attempt.effect.operation
        self.confirmed.add(op)
        if op == "bag_add" and attempt.count == 0 and attempt.price:
            self.line = ConfirmedLine(
                attempt.product, attempt.color, attempt.price, int(attempt.quantity)
            )

    def observe(self, obs: Observation) -> None:
        if self.initial_count is None:
            self.initial_count = cart_count(obs)
        if lab_path(obs) == "/guide":
            self.voucher = Voucher.read(obs)
        if lab_path(obs) == "/" and not obs.modal:
            self.offers, self.cheapest = filtered_offers(obs)

    def prepare(
        self, obs: Observation, el: Element, action: Action, *, visual: bool
    ) -> WriteAttempt | Outcome | None:
        path = lab_path(obs)
        op = _operation(path, el, action)
        if not op:
            return None
        effect = ActionEffect(operation=op, status="prevented")
        qty = _field(obs, "预约人数" if op == "reserve" else "数量")
        count = cart_count(obs)
        product = obs.title.split(" · ")[0]
        attempt = WriteAttempt(effect, path, count, qty, product)
        if op == "bag_add":
            attempt.price = displayed_price(obs)
            attempt.color = selected_color(obs.text or obs.ax)
        if op == "reserve":
            slots = [e.name for e in obs.elements if e.checked and e.context == "场次"]
            attempt.slot = slots[0] if len(slots) == 1 else ""
            effect.before = f"{product} · {attempt.slot or '未选场次'} · {qty or '?'} 人"
        elif op == "redeem":
            codes = [
                e.value.strip().upper()
                for e in obs.elements
                if e.role == "textbox" and e.name in COUPON_LABELS and not e.sensitive
            ]
            attempt.coupon = codes[0] if len(codes) == 1 else ""
            attempt.voucher = self.voucher
            attempt.line = self.line
            attempt.price = _money(obs.text or obs.ax, "商品小计")
            effect.before = "已填写优惠码" if attempt.coupon else "未填写优惠码"
        else:
            effect.before = f"购物袋 {count if count is not None else '?'} 件"
        issue = self._issue(obs, attempt)
        if issue:
            detail = "本次写入未获确认，已拦截，请核对截图和目标" if visual else issue
            return Outcome(ok=False, code="precondition", detail=detail, effect=effect)
        effect.status = "not_sent"
        return attempt

    def _issue(self, obs: Observation, attempt: WriteAttempt) -> str:
        want = self.want
        op = attempt.effect.operation
        if self.uncertain:
            return "上次写入结果不明，已停止后续写入"
        if op in self.confirmed:
            return "该操作已有成功回执，已拦截重复提交。请直接核对结果"
        if (
            not want
            or want.kind in {"order", "compare", "quote"}
            or re.search(r"只读|不要|禁止|仅查", self.goal)
        ):
            return "目标未明确授权这项写入，已拦截"
        if op == "reserve":
            if want.kind != "booking" or attempt.product != "山野观星":
                return "该活动与预约目标不一致，已拦截提交"
            if attempt.quantity != str(want.quantity):
                return "预约人数与要求不一致，先调整人数再确认"
            full = any(e.disabled and e.name == f"{want.first} 已满" for e in obs.elements)
            intended = want.backup if full else want.first
            if not intended or attempt.slot != intended:
                return "请按要求选择场次，只有首选明确已满时才能改选用户指定的备选"
            return ""
        if want.kind not in {"cheapest", "bag", "coupon"}:
            return "当前目标未授权修改购物袋"
        if op == "bag_remove":
            return "目标未要求移除已有商品，已拦截"
        if op == "bag_quantity":
            # All supported bag goals specify an increment. Overwriting a line
            # would silently replace an unknown number of pre-existing items.
            return "目标要求加购，未授权改写购物袋中原有商品的数量"
        if want.kind == "coupon" and not self.voucher:
            return "请先打开会员指南核对唯一有效的优惠码和门槛，再继续操作"
        if op == "redeem":
            if (
                want.kind != "coupon"
                or not self.voucher
                or "bag_add" not in self.confirmed
                or attempt.coupon != self.voucher.code
                or attempt.price is None
                or attempt.price < self.voucher.minimum
                or self.initial_count is None
                or attempt.count != self.initial_count + want.quantity
            ):
                return "请先核对加购回执、金额门槛与最新会员优惠码，暂勿提交"
            if "已使用 " in (obs.text or obs.ax):
                return "页面已显示用券回执，已拦截重复提交"
            if not attempt.line or not attempt.line.matches(obs, 0):
                return "购物袋明细与加购回执不符或金额不明确，已拦截用券"
            return ""
        if attempt.count is None or attempt.count != self.initial_count:
            return "购物袋数量已变化或不明确，已拦截再次加购。请先查看购物袋"
        if want.kind == "coupon" and attempt.count:
            return "购物袋已有商品，无法确认优惠码的适用范围，暂勿加购"
        if attempt.quantity != str(want.quantity):
            return "数量与用户要求不一致，先更正数量再加购"
        if want.products and attempt.product not in want.products:
            return "当前商品与要求不一致，请返回核对目标商品"
        if (
            not attempt.price
            or attempt.product not in (obs.text or obs.ax)
            or (self.offers and self.offers.get(attempt.product) != attempt.price)
        ):
            return "商品身份、标价或库存与列表证据不一致，请返回重新核对"
        if not want.within_budget(attempt.price) or (
            want.total_limit is not None and attempt.count
        ):
            return "单价或合计超出授权范围，或原有商品金额不明，暂勿加购"
        if (
            want.kind == "coupon"
            and self.voucher
            and attempt.count == 0
            and attempt.price * want.quantity < self.voucher.minimum
        ):
            return "所需数量达不到优惠门槛，不能自行增加数量，已拦截加购"
        if want.kind == "cheapest" and (
            self.cheapest != attempt.product
            or not re.search(r"背包\s*/\s*现货", obs.text or obs.ax)
        ):
            return "请先筛选背包，核对最低有货单价和预算，暂勿加购"
        if want.color and attempt.color != want.color:
            return "尚未确认所需的颜色，先检查已选规格"
        return ""
