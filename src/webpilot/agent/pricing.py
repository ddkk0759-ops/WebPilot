"""Read-only arithmetic on the currently visible simulated product, with no catalogue access."""

from __future__ import annotations

import re
from dataclasses import dataclass

from webpilot.lab.intent import Intent, parse_goal
from webpilot.lab.writes import lab_path
from webpilot.models import Observation


@dataclass(frozen=True, slots=True)
class Estimate:
    name: str
    quantity: int
    price: int
    comparison: str
    sold_out: bool

    @property
    def total(self) -> int:
        return self.quantity * self.price

    def answer(self) -> str:
        text = f"{self.name}，单价 {self.price} 元，{self.quantity} 件合计 {self.total} 元"
        if self.comparison:
            text += "，" + self.comparison
        if self.sold_out:
            text += "。商品售罄"
        return text + "。仅试算，未加购。"


def _listing(content: str, name: str) -> tuple[int, bool] | None:
    """Only read a single product block with one label, one price and a stock flag."""
    # Do not ignore an unreadable second currency value, even if the first one parses.
    if len(re.findall("[¥￥]", content)) != 1:
        return None
    price = re.findall(r"^(?:strong: )?[¥￥][ \t]*([1-9][0-9]{0,6})[ \t]*$", content, re.M)
    stock = re.findall(r"现货|售罄", content)
    if (
        len(price) != 1
        or len(stock) != 1
        or not re.search(rf"^(?:heading: )?{re.escape(name)}$", content, re.M)
        or not re.search(r"/[^\S\n]*(?:现货|售罄)$", content, re.M)
    ):
        return None
    return int(price[0]), stock[0] == "售罄"


def estimate(want: Intent, obs: Observation) -> Estimate | None:
    """Only answer on the matching detail page. Never use a selected quantity as the goal."""
    if (
        want.kind != "quote"
        or not lab_path(obs).startswith("/product/")
        or obs.modal
        or obs.truncated
        or not set(obs.channels).intersection({"dom", "ax"})
        or len(want.products) != 1
        or not 1 <= want.quantity <= 8
        or (want.limit is not None and want.total_limit is not None)
    ):
        return None
    name = want.products[0]
    if obs.title.split(" · ")[0] != name:
        return None
    # A DOM-only or AX-only trial cannot use values hidden from that channel.
    readings = [
        _listing(content, name)
        for channel, content in (("dom", obs.text), ("ax", obs.ax))
        if channel in obs.channels
    ]
    if not readings[0] or len(set(readings)) != 1:
        return None
    price, sold = readings[0]
    comparison = ""
    for label, limit, amount in (
        ("单价", want.limit, price),
        ("合计", want.total_limit, price * want.quantity),
    ):
        if limit is None:
            continue
        if limit == amount:
            comparison = f"正好达到{label}上限"
        elif limit < amount:
            comparison = f"超出{label}上限 {amount - limit} 元"
        else:
            comparison = f"低于{label}上限 {limit - amount} 元"
        comparison += f"（按整元上限 {limit} 元计）"
    return Estimate(name, want.quantity, price, comparison, sold)


def pricing_hint(goal: str, obs: Observation) -> str:
    """Keep read-only model decisions grounded in data available to the rules planner."""
    path = lab_path(obs)
    if not path or obs.modal or obs.truncated or not {"dom", "ax"}.intersection(obs.channels):
        return ""
    want = parse_goal(goal)
    if not want or want.kind != "quote":
        return ""
    name = want.products[0]
    boundary = "用户只要查价。不要修改数量、选择颜色、加入购物袋或用券。"
    if path == "/":
        targets = [
            e.id
            for e in obs.elements
            if e.role == "link"
            and e.name == name
            and e.visible
            and not (e.disabled or e.sensitive or e.center_covered)
        ]
        if len(targets) == 1:
            return boundary + f"用 click 打开 [{targets[0]}] {name} 的商品详情核对单价。"
    if item := estimate(want, obs):
        return (
            boundary
            + f"当前详情页的标价计算结果为 {item.price} × {item.quantity} = {item.total} 元。"
            + f"请核对后用 finish 提交试算，target 为 null，value 为“{item.answer()}”。"
        )
    return boundary + f"请查找{name}的详情页。单价不明确时不要猜测。"
