"""Bind rendered fields to the evaluator's state in one browser turn.

This module belongs to the isolated store's evaluator. The planner and the
executor cannot use these selectors or the private journal to propose actions.
"""

from __future__ import annotations

import re

from playwright.async_api import Page
from pydantic import Field, ValidationError

from webpilot.lab.delivery import LABELS
from webpilot.lab.intent import Intent
from webpilot.lab.journal import Journal, bag_lines
from webpilot.lab.world import World
from webpilot.models import Schema

_SNAPSHOT = r"""() => {
  const show = n => n?.getClientRects().length &&
    n.checkVisibility({opacityProperty:true, visibilityProperty:true});
  const value = n => !show(n) ? "" :
    (n.matches("select") ? n.selectedOptions[0]?.label || "" : n.innerText).replace(/\s/g,"");
  const get = (root, selector) => {
    const nodes = root.querySelectorAll(selector);
    return nodes.length === 1 ? value(nodes[0]) : "";
  };
  const lines = selector => Array.from(document.querySelectorAll(selector), n => {
    const label = n.querySelector("span") || n.firstChild;
    return [show(n) && label ? (label.nodeType === 3 ? label.textContent.replace(/\s/g,"") : value(label)) : "",
            get(n, "b,strong")];
  });
  const items = Array.from(document.querySelectorAll(".bag-view .item"), row =>
    ["h3","p","select",":scope > b"].map(key => get(row,key)));
  return {
    text:document.body.innerText, journal:window.__webpilotSimulation?.snapshot(),
    count:get(document,"#count"), items,
    listing:["h1","strong",".eyebrow"].map(key => get(document, ".product-view .details > " + key)),
    totals:lines(".bag-view aside .line"), notice:get(document,"#notice"),
    event:[get(document,".receipt h1"), get(document,".receipt h2")],
    reservation:lines(".receipt .line"),
    shipment:[get(document,".shipment h3"), get(document,".shipment p")],
    lookup:document.querySelector("#lookup input")?.value.trim().toUpperCase() || "",
    delivery:lines(".shipment .line")
  };
}"""


class Receipt(Schema):
    text: str
    journal: Journal
    count: str
    items: list[tuple[str, str, str, str]]
    totals: list[tuple[str, str]]
    notice: str
    event: tuple[str, str]
    reservation: list[tuple[str, str]]
    shipment: tuple[str, str]
    delivery: list[tuple[str, str]]
    lookup: str = Field(default="", exclude_if=lambda v: not v)
    listing: tuple[str, str, str] = Field(default=("", "", ""), exclude_if=lambda v: not any(v))

    def agrees(self, intent: Intent, world: World) -> bool:
        state = self.journal.state
        if intent.kind == "order":
            order = world.order(intent.order)
            return (
                self.lookup == order.number
                and self.shipment == ("物流回执", "订单编号" + order.number)
                and self.delivery
                == [(LABELS[key], "".join(getattr(order, key).split())) for key in intent.delivery]
            )
        if intent.kind == "booking":
            booking = state["booking"]
            return self.event == ("模拟预约成功", "山野观星") and self.reservation == [
                ("已确认场次", "".join(booking["slot"].split())),
                ("预约人数", f"{booking['qty']}人"),
            ]
        if intent.kind == "compare":
            for name in intent.products:
                product = world.product(name)
                title, specs = self.journal.products.get(f"/product/{product.sku}", ("", ""))
                if title != name or re.findall(r"净重(\d+)克", specs) != [str(product.weight)]:
                    return False
            return True
        if intent.kind == "quote":
            item = world.product(intent.products[0])
            status = "现货" if item.stock else "售罄"
            return self.listing == (item.name, f"¥{item.price}", f"{item.category}/{status}")
        lines = bag_lines(state["bag"], world)
        if not lines:
            return False
        products = {p.sku: p for p in world.products}
        items = []
        subtotal = 0
        for (sku, color), qty in lines.items():
            p = products[sku]
            subtotal += p.price * qty
            items.append(
                (p.name, f"{color or '标准款'}·单价¥{p.price}", str(qty), f"¥{p.price * qty}")
            )
        discount = (
            world.reduction
            if state.get("coupon") == world.coupon and subtotal >= world.minimum
            else 0
        )
        return (
            self.count == str(sum(lines.values()))
            and sorted(self.items) == sorted(items)
            and (not discount or self.notice == "已使用" + world.coupon)
            and self.totals
            == [
                ("商品小计", f"¥{subtotal}"),
                ("会员减免", f"−¥{discount}"),
                ("应付金额", f"¥{subtotal - discount}"),
            ]
        )


async def read_receipt(page: Page) -> Receipt | None:
    data = await page.evaluate(_SNAPSHOT)
    try:
        return Receipt.model_validate(data)
    except ValidationError:
        return None
