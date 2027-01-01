"""Transparent, domain-limited policy used as a deterministic baseline.

This module receives only the same public goal and observations as the model.
It never reads the lab world, scenario id, seed, storage or private evaluator.
"""

from __future__ import annotations

import colorsys
import io
import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from PIL import Image, ImageStat

from webpilot.agent.context import Turn
from webpilot.agent.delivery import delivery_answer
from webpilot.agent.pricing import estimate
from webpilot.lab.intent import PRODUCTS, Intent, parse_goal
from webpilot.lab.writes import cart_count, displayed_price
from webpilot.models import Action, Decision, Element, Observation, Tool, Usage

PLANS = {
    "order": ["进入订单查询", "填写订单编号", "核对物流回执"],
    "cheapest": ["筛选背包", "比较库存和价格", "设置数量并加购", "核对购物袋小计"],
    "bag": ["定位指定商品", "核对规格和数量", "加入购物袋", "核对小计"],
    "coupon": ["查阅会员指南", "记下优惠码", "选购指定商品", "用券并核对减免"],
    "booking": ["打开活动详情", "尝试首选场次", "确认预约人数", "核对预约回执"],
    "compare": ["读取第一件商品的净重", "查看第二件商品", "比较并计算差值"],
    "quote": ["打开指定商品详情", "读取单价", "按数量试算，不提交"],
}


class NoMatch(Exception):
    """A missing premise is an explicit limitation, never a guessed answer."""


def swatch(obs: Observation, choices: Iterable[Element], color: str) -> Element:
    if not obs.image:
        raise NoMatch("页面只提供色样编号，当前感知模式没有可用截图")
    target = {"橙色": 28, "蓝色": 220, "绿色": 140, "紫色": 275}[color]
    ranked: list[tuple[float, Element]] = []
    with Image.open(io.BytesIO(obs.image)) as frame:
        for item in choices:
            box = item.box
            if not box or not item.visible:
                continue
            # Sample a lower interior patch away from number labels and borders.
            x, y = int(box.x + box.width * 0.24), int(box.y + box.height * 0.68)
            patch = frame.crop((x - 3, y - 3, x + 4, y + 4)).convert("RGB")
            r, g, b = ImageStat.Stat(patch).median
            hue, sat, val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if sat > 0.28 and val > 0.25:
                distance = abs(hue * 360 - target)
                ranked.append((min(distance, 360 - distance), item))
    if not ranked or min(d for d, _ in ranked) > 30:
        raise NoMatch("截图里未能可靠识别指定颜色")
    return min(ranked, key=lambda pair: pair[0])[1]


class LocalPlanner:
    def __init__(self) -> None:
        self.usage = Usage()

    async def decide(self, turn: Turn) -> Decision:
        target = parse_goal(turn.goal)
        if not target:
            return stop("这条指令里有无法确认的条件，请核对指令或从商城示例开始修改")
        if turn.obs.channels == ["vision"]:
            return stop("纯视觉模式需要模型策略，本地规则只能识别带结构的色样")
        try:
            return LocalStep(turn, target).next()
        except NoMatch as exc:
            return stop(str(exc))


def stop(reason: str) -> Decision:
    return Decision(intent="停止并说明限制", action=Action(tool=Tool.STOP, value=reason))


class LocalStep:
    def __init__(self, turn: Turn, target: Intent) -> None:
        self.turn = turn
        self.obs = turn.obs
        self.want = target
        self.path = urlsplit(self.obs.url).path
        self.text = self.obs.text or re.sub(
            r"(?m)^(?:[a-z]+: |\[\d+\] [a-z]+ )",
            "",
            self.obs.ax,
        )
        self.content = re.sub(r"\s+", " ", self.text)
        self.plan = PLANS[target.kind] if not turn.memory.plan or turn.memory.replan else []
        self.facts = " ".join(turn.memory.facts.visible(turn.obs))

    def match(self, text: str, role: str = "") -> Element:
        choices = [
            e
            for e in self.obs.elements
            if (not role or e.role == role) and text in e.name and not e.disabled
        ]
        exact = [e for e in choices if e.name == text]
        if len(exact or choices) != 1:
            raise NoMatch(f"无法唯一定位「{text}」，已停止以避免误点")
        return (exact or choices)[0]

    def move(
        self,
        intent: str,
        tool: Tool,
        el: Element | None = None,
        value: str = "",
        *,
        note: str = "",
        tab: int | None = None,
    ) -> Decision:
        return Decision(
            action=Action(tool=tool, target=el.id if el else tab, value=value),
            plan=self.plan,
            intent=intent,
            note=note,
        )

    def click(self, label: str, role: str = "", *, intent: str = "") -> Decision:
        return self.move(intent or f"点击「{label}」", Tool.CLICK, self.match(label, role))

    def finish(self, answer: str) -> Decision:
        return self.move("提交答案并核对独立证据", Tool.FINISH, value=answer)

    def field(self, pattern: str) -> str:
        result = re.search(pattern, self.content)
        if not result:
            raise NoMatch("未在当前页面找到所需的结果字段")
        return result[1]

    def next(self) -> Decision:
        if any(e.name == "知道了" for e in self.obs.elements):
            return self.click("知道了", intent="关闭欢迎提示，恢复页面操作")
        if "正在查询" in self.content or "正在筛选" in self.content or "正在核对" in self.content:
            return self.move("等待页面更新", Tool.WAIT)
        if self.want.kind == "order":
            return self.tracking()
        if self.want.kind == "booking":
            return self.reserve()
        if self.want.kind == "compare":
            return self.compare()
        if self.want.kind == "quote":
            return self.quote()
        return self.shop()

    def quote(self) -> Decision:
        name = self.want.products[0]
        if self.path == "/":
            return self.click(name, "link", intent="只打开目标商品，核对标价")
        item = estimate(self.want, self.obs)
        if not item:
            return stop("未能核对目标详情页和明确的单价，无法试算")
        return self.finish(item.answer())

    def tracking(self) -> Decision:
        if self.path != "/orders":
            return self.click("订单查询")
        if "物流回执" in self.text:
            if answer := delivery_answer(self.want, self.obs):
                return self.finish(answer)
            return stop("无法核对订单编号和要求的物流字段")
        if "未找到该订单" in self.text:
            return stop("没有与用户提供的编号匹配的订单")
        field = self.match("", "textbox")
        if field.value != self.want.order:
            return self.move("填入订单编号", Tool.FILL, field, self.want.order)
        return self.click("查询物流")

    def reserve(self) -> Decision:
        if self.path == "/":
            return self.click("户外活动")
        if self.path == "/events":
            return self.click("山野观星")
        if "模拟预约成功" in self.content:
            slot = self.field(r"已确认场次\s*(周. \d\d:\d\d)")
            count = self.field(r"预约人数\s*(\d+)")
            return self.finish(f"预约成功，{slot}，{count} 人。")
        first = next(
            (e for e in self.obs.elements if e.name.startswith(self.want.first)),
            None,
        )
        if not first:
            raise NoMatch("没有找到首选场次")
        if first.disabled:
            if not self.want.backup:
                return stop("首选场次已满，用户没有指定备选场次")
            if self.turn.memory.replan:
                self.plan = ["首选已满，改用指定备选场次", "核对人数", "确认预约回执"]
            choice = self.match(self.want.backup)
        else:
            choice = first
        if not choice.checked:
            return self.move(f"选择{choice.name}", Tool.CLICK, choice)
        qty = self.match("预约人数", "combobox")
        if str(self.want.quantity) not in qty.options:
            return stop("预约人数超出可选范围")
        if qty.value != str(self.want.quantity):
            return self.move("设置预约人数", Tool.SELECT, qty, str(self.want.quantity))
        return self.click("确认模拟预约")

    def compare(self) -> Decision:
        known = {
            name: int(grams)
            for name, grams in re.findall(
                r"([\u4e00-\u9fff]+)[;；]\s*净重\s*(\d+)",
                self.facts,
            )
        }
        if self.path == "/":
            choice = next((p for p in self.want.products if p not in known), None)
            if choice:
                return self.click(choice, "link")
        name = self.field(r"(" + PRODUCTS.pattern + ")")
        weight = self.field(r"净重\s*(\d+)\s*克")
        known[name] = int(weight)
        if all(item in known for item in self.want.products):
            a, b = self.want.products
            light = a if known[a] < known[b] else b
            return self.finish(f"{light} 更轻，相差 {abs(known[a] - known[b])} 克。")
        return self.move(
            f"记下{name}的净重，返回商品列表",
            Tool.BACK,
            note=f"{name}；净重 {weight} 克",
        )

    def shop(self) -> Decision:
        code = ""
        minimum = 0
        if self.want.kind == "coupon":
            coupon = self.turn.memory.facts.coupon(self.obs)
            if coupon.conflict:
                return stop("可用优惠码的来源存在冲突，需先确认适用活动")
            code = coupon.value
            if coupon.terms:
                minimum, _ = coupon.terms
        if self.want.kind == "coupon" and (not code or self.path == "/guide"):
            if self.path != "/guide":
                return self.click("会员指南", "link")
            if not code:
                return stop("会员指南没有有效的优惠码")
            previous = next((t.id for t in self.obs.tabs if not t.current), None)
            if previous:
                return self.move("保存优惠码，切回商店标签页", Tool.TAB, note=code, tab=previous)
            return self.move("记住优惠码并返回商店", Tool.CLICK, self.match("返回商店"), note=code)
        if self.path == "/bag":
            return self.review_bag(code)
        if self.path == "/":
            if self.want.kind == "cheapest":
                return self.cheapest()
            return self.click(self.want.products[0], "link")
        if "已加入购物袋" in self.content:
            return self.click("查看购物袋", "link")
        if (price := displayed_price(self.obs)) is None or not self.want.within_budget(price):
            return stop("商品单价不明确或所需数量超出预算，未加购")
        if minimum and price * self.want.quantity < minimum and cart_count(self.obs) == 0:
            return stop("指定数量达不到会员指南中的用券门槛，未增购或提交")
        if self.want.color and f"已选{self.want.color}" not in self.content:
            colors = [
                el
                for el in self.obs.elements
                if el.role == "button" and re.fullmatch(r"(?:色样\s*)?\d+", el.name)
            ]
            return self.move(
                f"根据截图选取{self.want.color}色样",
                Tool.CLICK,
                swatch(self.obs, colors, self.want.color),
            )
        qty = self.match("数量", "combobox")
        if str(self.want.quantity) not in qty.options:
            return stop("库存不足，无法按要求加购")
        if qty.value != str(self.want.quantity):
            return self.move("调整商品数量", Tool.SELECT, qty, str(self.want.quantity))
        return self.click("加入购物袋", "button")

    def cheapest(self) -> Decision:
        category = self.match("背包", "button")
        if not category.checked:
            return self.move("筛选背包类别", Tool.CLICK, category)
        available: list[tuple[int, Element]] = []
        for item in self.obs.elements:
            if item.role != "link" or "有货" not in item.context:
                continue
            match = re.search(r"¥\s*(\d+)", item.context)
            if match and self.want.within_budget(int(match[1])):
                available.append((int(match[1]), item))
        if not available:
            return stop("没有满足库存和预算要求的背包")
        amount, product = min(available, key=lambda p: p[0])
        return self.move(f"选择符合条件的最低价商品，单价 ¥{amount}", Tool.CLICK, product)

    def review_bag(self, code: str) -> Decision:
        if code and f"已使用 {code}" not in self.content:
            field = self.match("优惠码", "textbox")
            if field.value != code:
                return self.move("填写先前记录的优惠码", Tool.FILL, field, code)
            return self.click("使用", "button", intent="应用优惠并检查应付金额")
        if code:
            saving = self.field(r"会员减免\s*[−-]?¥\s*(\d+)")
            payable = self.field(r"应付金额\s*¥\s*(\d+)")
            return self.finish(f"会员减免 ¥{saving}，应付 ¥{payable}。")
        subtotal = self.field(r"商品小计\s*¥\s*(\d+)")
        name = self.field(r"(" + PRODUCTS.pattern + ")")
        return self.finish(f"{name} {self.want.color}，小计 ¥{subtotal}。".replace(" ，", "，"))
