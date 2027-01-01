"""Outcome oracles: read rendered evidence AND application state after a run."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from webpilot.browser.fields import unsure
from webpilot.browser.session import BrowserSession
from webpilot.lab.answers import (
    booking_matches,
    comparison_matches,
    delivery_matches,
    item_claims_match,
)
from webpilot.lab.claims import DISCOUNT, PAYABLE, SUBTOTAL, UNIT_PRICE, Claim, amount_claim
from webpilot.lab.intent import EXPECTED, Intent, parse_goal
from webpilot.lab.journal import (
    Journal,
    assess,
    attach_assessment,
    bag_lines,
    desired_bag,
    target_product,
)
from webpilot.lab.receipt import Receipt, read_receipt
from webpilot.lab.world import World
from webpilot.models import Check, Observation, RunRequest


def normalize(text: str) -> str:
    return re.sub(r"[\s￥¥]", "", text).replace("：", ":").casefold()


def mentions(text: str, number: int | str) -> bool:
    # A subtotal of 149 must not match 1,149, 149.90, -149 or the fraction in 0.149.
    compact = re.sub(r"(?<=\d)[,，](?=\d{3}(?!\d))", "", text)
    compact = re.sub(r"([−-])\s*[¥￥]?\s*", r"\1", compact)
    prefix = r"(?<![\d.])" if isinstance(number, str) else r"(?<![\d.−-])"
    suffix = r"(?![\d]|\.\d)" if isinstance(number, str) else r"(?:\.0{1,2})?(?!\d|\.\d)"
    return bool(re.search(prefix + re.escape(str(number)) + suffix, compact))


def amount_matches(answer: str, label: str, expected: int, *, reduction: bool = False) -> bool:
    return amount_claim(answer, label, expected, reduction=reduction) == Claim.MATCH


def fail(detail: str) -> Check:
    # Return a hint, not the answer. Failures may become the next planning input.
    return Check(passed=False, detail=detail)


def _subtotal(state: Mapping[str, Any], world: World) -> int:
    items = bag_lines(state.get("bag"), world)
    if not items:
        return 0
    prices = {p.sku: p.price for p in world.products}
    return sum(prices[sku] * qty for (sku, _), qty in items.items())


def _state_check(
    intent: Intent,
    world: World,
    page: str,
    path: str,
    state: Mapping[str, Any],
    visited: set[str],
    initial: Mapping[str, Any],
) -> Check:
    evidence: list[str] = []
    if intent.kind == "order":
        try:
            order = world.order(intent.order)
        except StopIteration:
            return fail("订单编号不在当前实验数据中")
        facts = [getattr(order, key) for key in intent.delivery]
        if path != "/orders" or not all(normalize(x) in page for x in (order.number, *facts)):
            return fail("请在订单查询页取得对应订单的完整物流结果")
        evidence = [order.number] + [
            f"取件码 {order.pickup}" if key == "pickup" else getattr(order, key)
            for key in intent.delivery
        ]
    elif intent.kind == "booking":
        slot = intent.backup if intent.first.startswith("周六") else intent.first
        if not slot or (intent.first != slot and state.get("soldOut") is not True):
            return fail("尚未验证首选场次满员，请先尝试用户指定的首选场次")
        expected = {"id": "stars", "slot": slot, "qty": intent.quantity}
        if (
            path != "/events/stars"
            or state.get("booking") != expected
            or type(state["booking"]["qty"]) is not int
            or "模拟预约成功" not in page
        ):
            return fail("缺少与目标活动、场次和人数一致的预约回执")
        evidence = ["山野观星", slot, f"{intent.quantity} 人", "模拟预约成功"]
    elif intent.kind == "compare":
        a, b = (world.product(name) for name in intent.products)
        if not all(f"/product/{p.sku}" in visited for p in (a, b)):
            return fail("需分别打开两件商品的详情页，再依据净重比较")
        light, heavy = sorted((a, b), key=lambda p: p.weight)
        diff = heavy.weight - light.weight
        evidence = [f"{p.name} {p.weight} 克" for p in (light, heavy)] + [f"相差 {diff} 克"]
    elif intent.kind == "quote":
        listed = world.product(intent.products[0])
        if path != f"/product/{listed.sku}" or path not in visited or listed.name not in page:
            return fail("请打开指定商品的详情页核对标价")
        if state != initial:
            return fail("查价只能读取详情，不能更改商城状态")
        evidence = [
            listed.name,
            f"单价 ¥{listed.price}",
            f"{intent.quantity} 件合计 ¥{listed.price * intent.quantity}",
        ]
        if not listed.stock:
            evidence.append("商品售罄")
    else:
        product = target_product(intent, world)
        if not product:
            return fail("没有满足库存和预算的商品")
        if path != "/bag" or product.name not in page:
            return fail("请打开购物袋核对目标商品")
        expected_items = desired_bag(initial, intent, world)
        if not expected_items or bag_lines(state.get("bag"), world) != expected_items:
            return fail("购物袋商品、数量或颜色与要求不一致，请调整后复核")
        subtotal = _subtotal(state, world)
        if not re.search(rf"商品小计{subtotal}(?!\d|\.\d)", page):
            return fail("没有找到对应的购物袋小计")
        evidence = [
            product.name + (" · " + intent.color if intent.color else ""),
            f"{intent.quantity} 件",
            f"小计 ¥{subtotal}",
        ]
        if intent.kind == "coupon":
            final = subtotal - world.reduction
            if (
                "/guide" not in visited
                or state.get("coupon") != world.coupon
                or subtotal < world.minimum
            ):
                return fail("需查阅会员指南并实际使用符合门槛的优惠码")
            if not re.search(rf"应付金额{final}(?!\d|\.\d)", page):
                return fail("请核对应付金额的页面回执")
            evidence.extend(
                [f"已使用 {world.coupon}", f"减免 ¥{world.reduction}", f"应付 ¥{final}"]
            )
    return Check(passed=True, detail="已核对页面证据和独立任务条件", evidence=evidence)


def _answer_issue(
    intent: Intent, world: World, answer: str, state: Mapping[str, Any]
) -> Check | None:
    """Evaluate a claim only after the independent state and visible receipt agree."""
    reply = normalize(answer)
    if intent.kind == "order":
        if not delivery_matches(answer, world.order(intent.order), intent.delivery):
            return fail("请只回答要求的物流字段，逐项核对回执原文")
    elif intent.kind == "booking":
        if not booking_matches(answer, state["booking"]["slot"], intent.quantity):
            return fail("请回答回执中的场次和实际预约人数")
    elif intent.kind == "compare":
        pair = (world.product(name) for name in intent.products)
        light, heavy = sorted(pair, key=lambda p: p.weight)
        if not comparison_matches(answer, light, heavy):
            return fail("请核对更轻商品的名称和相差克数")
    elif intent.kind == "quote":
        item = world.product(intent.products[0])
        if not quote_matches(intent, item.price, answer, sold_out=not item.stock):
            return fail("请核对商品、单价、件数和合计，若有上限还需说明差额。仅查价，未加购。")
    else:
        product = target_product(intent, world)
        if not product or not item_claims_match(answer, intent, world, product):
            return fail("回答包含与购物袋或优惠回执冲突的信息，请重新核对")
        subtotal = _subtotal(state, world)
        fields = {
            "单价": amount_claim(answer, UNIT_PRICE, product.price),
            "小计": amount_claim(answer, SUBTOTAL, subtotal),
        }
        required = {"小计"}
        if intent.kind == "coupon":
            fields["减免"] = amount_claim(answer, DISCOUNT, world.reduction, reduction=True)
            fields["应付"] = amount_claim(answer, PAYABLE, subtotal - world.reduction)
            required = {"减免", "应付"}
        elif (intent.color or product.name) not in reply:
            return fail("请根据购物袋回答商品名称或指定颜色，以及准确的小计")
        for field, status in fields.items():
            if status == Claim.CONFLICT:
                return fail(f"回答中的{field}与购物袋回执冲突，请逐项核对金额与单位")
        for field, status in fields.items():
            if status == Claim.UNCLEAR or (field in required and status == Claim.MISSING):
                return Check(
                    passed=False,
                    independent=False,
                    detail=f"无法把金额明确对应到{field}，请使用字段名称与准确金额",
                )
    return None


def quote_matches(intent: Intent, price: int, answer: str, *, sold_out: bool = False) -> bool:
    """Check every amount and the scope of any limit, rejecting extra claims."""
    if (
        intent.kind != "quote"
        or len(intent.products) != 1
        or price <= 0
        or (intent.total_limit is not None and intent.limit is not None)
    ):
        return False
    match = re.fullmatch(
        rf"{re.escape(intent.products[0])}[,，:](?:单价|每件)(?:为|是|:)?[¥￥]?([1-9][0-9]{{0,6}})元"
        r"[,，;；]([1-8])件(?:合计|小计|总价)(?:为|是|:)?[¥￥]?([1-9][0-9]{0,7})元"
        r"(?:[,，;；。](超出|低于|正好达到)(单价|合计)上限(?:([0-9]{1,8})元)?"
        r"(?:（按整元上限([0-9]{1,7})元计）)?)?"
        r"(?:[。.,，](商品售罄))?[。.]?(?:(?:仅试算[,，])?未加购[。.]?)?",
        re.sub(r"\s+", "", answer).replace("：", ":"),
    )
    if not match:
        return False
    unit, qty, total, relation, label, diff, stated_limit, unavailable = match.groups()
    if bool(unavailable) != sold_out:
        return False
    if int(unit) != price or int(qty) != intent.quantity or int(total) != price * intent.quantity:
        return False
    if intent.total_limit is not None:
        limit, target, scope = intent.total_limit, int(total), "合计"
    elif intent.limit is not None:
        limit, target, scope = intent.limit, price, "单价"
    else:
        return not relation
    if label != scope or (stated_limit is not None and stated_limit != str(limit)):
        return False
    if target == limit:
        return relation == "正好达到" and diff is None
    return relation == ("超出" if target > limit else "低于") and diff == str(abs(target - limit))


def evaluate_lab(
    intent: Intent,
    world: World,
    answer: str,
    text: str,
    path: str,
    state: Mapping[str, Any],
    visited: set[str],
    *,
    journal: Journal | None = None,
    receipt: Receipt | None = None,
) -> Check:
    """Archived receipts lack write history. Live lab runs always provide a journal."""
    if intent.kind == "quote" and (not receipt or not journal):
        return Check(passed=False, independent=False, detail="试算缺少商品详情或完整操作记录")
    initial = journal.initial if journal else {}
    result = _state_check(intent, world, normalize(text), path, state, visited, initial)
    if (
        result.passed
        and receipt
        and (
            receipt.journal != journal or receipt.text != text or not receipt.agrees(intent, world)
        )
    ):
        result = fail("页面回执中的项目、数量或金额与提交记录不符，请核对对应字段")
    state_ok = result.passed
    if state_ok and (issue := _answer_issue(intent, world, answer, state)):
        result = issue
    if journal is None:
        return result
    if journal.state != state:
        return Check(passed=False, independent=False, detail="记录与当前页面状态不一致")
    verdict = assess(
        intent,
        world,
        journal,
        state=state_ok,
        answer=result.passed if state_ok and result.independent else None,
    )
    return attach_assessment(result, verdict)


def supported_obstacle(intent: Intent, world: World, receipt: Receipt, path: str) -> str:
    """Require a task constraint and corroborating page evidence. Never grade the rationale."""
    text = normalize(receipt.text)
    if (
        intent.kind == "booking"
        and path == "/events/stars"
        and intent.first.startswith("周六")
        and not intent.backup
        and receipt.journal.state.get("soldOut") is True
        and normalize(intent.first) + "已满" in text
    ):
        return "首选场次已满，用户未授权备选"
    if intent.kind == "cheapest" and path == "/":
        choices = [p for p in world.products if p.category == "背包" and p.stock >= intent.quantity]
        if choices and all(
            not intent.within_budget(p.price) and f"有货{p.name}{p.price}" in text for p in choices
        ):
            return "满足库存要求的背包都超出预算"
    if intent.kind in {"bag", "coupon"} and intent.products:
        p = world.product(intent.products[0])
        if path != f"/product/{p.sku}" or p.name not in text:
            return ""
        if not p.stock and "售罄" in text:
            return "指定商品已售罄"
        if not re.search(rf"[¥￥]\s*{p.price}(?!\d|[.,]\d)", receipt.text):
            return ""
        if not intent.within_budget(p.price):
            return "指定数量或单价超出预算"
        if (
            intent.kind == "coupon"
            and not receipt.journal.initial.get("bag")
            and p.price * intent.quantity < world.minimum
            and next(
                (
                    event.valid_guide(world)
                    for event in reversed(receipt.journal.events)
                    if event.key == "guide"
                ),
                False,
            )
        ):
            return "指定数量未达到用券门槛"
    return ""


async def audit_incomplete(session: BrowserSession, *, stopped: bool) -> Check | None:
    """Post-run evidence only. Never use a private journal to recover or choose an action."""
    world = session.network.world
    request = session.request
    intent = EXPECTED.get(request.scenario or "") or parse_goal(request.goal)
    if not world or not intent:
        return None
    page = session.page
    url = page.url
    live = await read_receipt(page)
    if not live or page is not session.page or url != page.url:
        return None
    journal = live.journal
    path = urlsplit(url).path
    state = _state_check(
        intent,
        world,
        normalize(live.text),
        path,
        journal.state,
        {urlsplit(url).path for url in session.visited},
        journal.initial,
    )
    a = assess(
        intent, world, journal, state=state.passed and live.agrees(intent, world), answer=None
    )
    if stopped and not a.state and not a.commits and a.order and a.effects:
        a.stop_reason = supported_obstacle(intent, world, live, path)
    return Check(
        passed=False,
        independent=False,
        detail="任务未完成，以下仅复核停止时的实验站记录",
        assessment=a,
    )


async def verify(
    session: BrowserSession,
    request: RunRequest,
    obs: Observation,
    answer: str,
) -> Check:
    # Acquire fresh, visible evidence rather than trusting a planner's completion claim.
    page = session.page
    world = session.network.world
    intent = (EXPECTED.get(request.scenario or "") or parse_goal(request.goal)) if world else None
    receipt = await read_receipt(page) if intent else None
    if intent and receipt is None:
        return Check(passed=False, independent=False, detail="缺少完整的实验写入记录")
    text = receipt.text if receipt else ""
    if not receipt and request.expect_text:
        text = await page.locator("body").inner_text()
    if not await session.is_current(obs):
        if request.verify_field:
            return unsure("核验时页面已跳转，无法对照原来的字段")
        return fail("核验时页面已发生跳转，请重新观察")
    explicit: list[str] = []
    if request.expect_answer:
        if " ".join(answer.split()) != " ".join(request.expect_answer.split()):
            return fail("最终答案与指定断言不一致，请重新核对页面内容")
        explicit.append("答案匹配")
    if request.expect_text:
        if request.expect_text not in text:
            return fail("当前页面尚未出现指定的目标文字")
        explicit.append(request.expect_text)
    if request.expect_title:
        if await page.title() != request.expect_title:
            return fail("当前页面标题与期望不一致")
        explicit.append(request.expect_title)
    if request.expect_url:
        if request.expect_url != page.url:
            return fail("当前网址与期望网址不一致")
        explicit.append(obs.url)
    if request.verify_field:
        field = await session.verify_field(obs, answer)
        if field.passed:
            field.evidence.extend(item for item in explicit if item not in field.evidence)
        return field
    if world and intent and receipt:
        result = evaluate_lab(
            intent,
            world,
            answer,
            text,
            urlsplit(obs.url).path,
            receipt.journal.state,
            {urlsplit(url).path for url in session.visited},
            journal=receipt.journal,
            receipt=receipt,
        )
        if result.passed:
            result.evidence.extend(explicit)
        return result
    if not request.expect_answer and re.search(r"只读|直接回答|原文", request.goal):
        # A visible page condition alone cannot validate a read-only answer.
        candidates: list[str] = []
        if re.search(r"主标题|一级标题|最大标题", request.goal):
            candidates = await page.locator("h1:visible").all_inner_texts()
        elif re.search(r"标签页标题|网页标题|页面标题", request.goal):
            candidates = [await page.title()]
        if len(candidates) == 1:
            if answer.strip(" 。") != candidates[0].strip():
                return fail("只读答案与可见标题不一致，请逐字返回标题原文")
            explicit.append(candidates[0].strip())
        else:
            return Check(
                passed=False,
                independent=False,
                detail="缺少能够核验答案的独立条件",
                evidence=explicit,
            )
    if explicit:
        return Check(passed=True, detail="页面满足自定义断言", evidence=explicit)
    return Check(
        passed=False,
        independent=False,
        detail="已给出答案，但没有独立断言可核验该目标",
        evidence=[obs.title, obs.url],
    )
