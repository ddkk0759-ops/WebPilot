"""Check the specific claims in a lab reply, separately from page state and history."""

from __future__ import annotations

import re
import unicodedata

from webpilot.lab.claims import CHINESE_NUMBER, NUMBER, counts_match, equal_number
from webpilot.lab.delivery import ALL, DeliveryField
from webpilot.lab.intent import PRODUCTS, Intent
from webpilot.lab.slots import clock_times, separate_time
from webpilot.lab.world import Order, Product, World


def compact(answer: str) -> str:
    return re.sub(r'[\s「」“”"《》]', "", unicodedata.normalize("NFKC", answer)).casefold()


_DATE = re.compile(rf"(?<!\d)(\d{{1,2}}|{CHINESE_NUMBER})月(\d{{1,2}}|{CHINESE_NUMBER})[日号]")
_MONTH_DAY = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])")
_CODE = re.compile(r"(?:取件码|提货码)(?:为|是)?:?([a-z0-9_-]+(?:[.]\d+)?)")


def _limited_reply(reply: str, order: Order, fields: tuple[DeliveryField, ...]) -> bool:
    """A restricted reply must be exhausted by the requested facts, once each."""
    reply = re.sub(
        rf"^(?:订单(?:编号|号)?:?)?{re.escape(order.number.casefold())}(?:的|[,:])?", "", reply
    )
    forms = {
        "state": rf"(?:(?:当前|目前)?(?:物流|配送)?状态(?:是|为)?:?)?{re.escape(order.state)}",
        "date": (
            r"(?:(?:预计)?(?:送达|到货)?(?:日期|时间)?(?:是|为|于)?:?)?"
            + re.escape(compact(order.date))
            + r"(?:送达|到货)?"
        ),
        "pickup": rf"(?:取件码|提货码)(?:是|为)?:?{re.escape(order.pickup)}",
    }
    remaining = set(fields)
    while remaining:
        for key in sorted(remaining):
            if match := re.match(forms[key], reply):
                reply = reply[match.end() :]
                remaining.remove(key)
                if remaining:
                    reply = re.sub(r"^[,。;、和]", "", reply)
                break
        else:
            return False
    return reply in ("", "。", ".")


def delivery_matches(answer: str, order: Order, fields: tuple[DeliveryField, ...] = ALL) -> bool:
    """All labelled fields must match, even if the right digits occur elsewhere."""
    reply = compact(answer)
    if fields != ALL:
        return bool(fields) and _limited_reply(reply, order, fields)
    dates = _DATE.findall(reply) + _MONTH_DAY.findall(reply)
    expected = [int(n) for n in re.findall(r"\d+", order.date)]
    codes = _CODE.findall(reply)
    states = set(
        re.findall(
            r"派送中|运输中|待取件|已签收|已退回|已拒收|已送达|已取消", reply.replace("已经", "已")
        )
    )
    if not dates or not codes or len(codes) != len(re.findall("取件码|提货码", reply)):
        return False
    if any(
        not (value == f"{n:02}" or equal_number(value, n))
        for date in dates
        for value, n in zip(date, expected, strict=True)
    ):
        return False
    return (
        states == {order.state}
        and all(name == order.product for name in PRODUCTS.findall(reply))
        and all(value == order.pickup for value in codes)
        and all(code == order.number.casefold() for code in re.findall(r"qy-[a-z0-9_-]+", reply))
        and not re.search(
            rf"(?:未|没有|并非|不是|不在|非|不再)(?:是|处于|在)?{order.state}|"
            r"(?:取件码|提货码|预计送达日期|物流状态):?(?:并非|不是|不为|有误|未知)|"
            rf"(?:并非|不是|不在|不为|不会在)(?:预计|于)?(?:\d{{1,2}}|{CHINESE_NUMBER})(?:月|/)",
            reply,
        )
    )


_REJECTED = re.compile(
    r"(?:未|没有|没|无法|不能)(?:能|成功|能成功)?(?:提交|预约|预订|订到|订上|订成|约到|约上|约成|报名|成功|确认)"
    r"|(?:预约|预订|报名)(?:未能成功|不成功|失败|已?取消|无效|不上|不到)"
    r"|(?:取消|撤销)(?:了)?预约|已(?:被)?(?:取消|撤销)|被拒|遭拒|约不[上到]|待确认|等待确认|候补"
    r"|满员|已满|名额.{0,5}用完|(?:不是|并非)周[一二三四五六日]"
)


def booking_matches(answer: str, slot: str, quantity: int) -> bool:
    # Keep a boundary in "19:00 2人". Time and date can be separate fields.
    reply = compact(separate_time(answer)).replace("星期", "周").replace("周天", "周日")
    reply = re.sub(r"(?:满员|已满|失败)后", r"\g<0>，", reply)
    if not counts_match(
        reply, "个|位|人|名", quantity, required=True, labels="人数|名额"
    ) or re.search(
        r"(?:人数|名额):?(?:不是|并非|不为)|(?:并非|不是|未预约)[\d一二两三]+(?:个|位|人|名)", reply
    ):
        return False
    target_day, target_time = slot.split()
    days: set[str] = set()
    times: set[str] = set()
    for clause in re.split("[，,。；;！!]", reply):
        mentioned = re.findall(r"周[一二三四五六日]", clause)
        if _REJECTED.search(clause):
            # A rejected *other* slot can precede the confirmed one.
            if target_day in mentioned or (
                not mentioned and not re.search(r"首选|第一场|首次|原场次", clause)
            ):
                return False
            continue
        if re.search(
            r"(?:不是|并非|不是在|不在)(?:\d|晚|上午|下午)"
            r"|(?:后|前|提前|延后|推迟|晚了|延迟)[\d半一二两三四五六七八九十]+(?:分钟|小时)",
            clause,
        ):
            return False
        days.update(mentioned)
        times.update(clock_times(clause))
    return days == {target_day} and times == {target_time}


def comparison_matches(answer: str, light: Product, heavy: Product) -> bool:
    """Validate the named subject, individual weights and every stated difference."""
    text = compact(answer)
    a, b = map(re.escape, (light.name, heavy.name))
    gap = heavy.weight - light.weight
    grams = rf"([−-]?(?:{NUMBER}))(?:克|g(?![a-z]))"
    for product in (light, heavy):
        weights = re.findall(
            re.escape(product.name)
            + r"(?:\((?:净重|重量)?|(?:的)?(?:净重|重量))(?:是|为)?:?"
            + grams,
            text,
        )
        if any(not equal_number(weight, product.weight) for weight in weights):
            return False
    text = re.sub(r"\((?:净重|重量)?(?:是|为)?:?" + grams + r"\)", "", text)
    if (
        light.name not in text
        or re.search(
            r"(?:克|g)(?:多|左右|以上|以下|或|至|到|[~−-]\d)|(?:相差|差距|差值)(?:并非|不是|不为|约)",
            text,
        )
        or re.search(r"(?:净重|重量)(?:都|均|一样|相同|相等)|一样重|同样重", text)
    ):
        return False
    # The grammar needs an explicit difference. A correct individual weight
    # somewhere in the answer cannot by itself satisfy the question.
    values = re.findall(
        r"(?:相差|差距|差值|差额|差异|差|轻|(?<!净)重)(?:了|是|为)?:?" + grams, text
    )
    if not values or any(not equal_number(value, gap) for value in values):
        return False
    # Reduce A比B更轻 to A更轻 so B is not mistaken for the subject.
    subject = text.replace(light.name + "比" + heavy.name, light.name).replace(
        heavy.name + "比" + light.name, heavy.name
    )
    lighter = r"(?:更轻|较轻|最轻)"
    heavier = r"(?:更重|较重|最重)"
    link = r"(?:的)?(?:商品|背包|一款)?(?:是|为)?:?"
    if re.search(
        rf"{a}(?:反而|是|为|明显)?(?:{heavier}|(?:并)?不(?:是)?{lighter}|并非{lighter}|不轻|重了?{grams})"
        rf"|{b}(?:反而|是|为|明显)?(?:{lighter}|轻了?{grams})"
        rf"|{lighter}{link}(?:并非|不是|非){a}|{lighter}{link}{b}|{heavier}{link}{a}"
        rf"|{lighter}{link},?(?:我|最终)?(?:选择|选中|选(?:了|的是)?){b}"
        rf"|{a}(?:没|没有|不如){b}(?:更)?轻",
        subject,
    ):
        return False
    return bool(
        re.search(rf"{lighter}{link}{a}|{a}(?:是|为)?(?:{lighter}|轻)", subject)
        or re.search(rf"{b}比{a}(?:{heavier}|重)", text)
    )


_DENIED = re.compile(
    r"(?:未|没有|没)(?:能|成功)?(?:加购|加入购物|添加|放入|放进|使用优惠|用券|选上)"
    r"|(?:加购|添加|加入|用券|兑换|抵扣)(?:未成功|失败)"
    r"|(?:优惠码?|优惠券)(?:并)?(?:无效|未生效|失效)|从购物[袋车](?:中)?(?:移除|删除)"
    r"|清空(?:了)?购物[车袋]|购物[袋车](?:(?:已|被|已经))?清空"
    r"|(?:加购|加入购物[袋车]|用券)(?:这一步|操作)?(?:没有|未)(?:完成|成功|生效)"
    r"|(?:未|没有|没)(?:使用|用)(?:这张|该|此)?(?:券|码)"
)


def item_claims_match(answer: str, intent: Intent, world: World, product: Product) -> bool:
    """Optional details must not contradict the actual cart."""
    reply = compact(answer)
    selected = re.escape(product.name)
    if _DENIED.search(reply) or re.search(
        rf"(?:不是|并非|未选择|没有购买|未购买){selected}|"
        rf"{selected}(?:未购买|没有选择|没有购买|已?售罄|缺货)",
        reply,
    ):
        return False
    for other in world.products:
        if other.sku == product.sku:
            continue
        name = re.escape(other.name)
        if re.search(
            rf"(?:商品名称|所选商品|已选商品|购买|买到|买|选|选中|选择|加购)(?:的|了)?(?:为|是)?:?{name}"
            rf"|{name}(?:已)?(?:加入购物|放入购物|商品小计|小计|合计)",
            reply,
        ):
            return False
    units = "件|支|顶|盏|把|个|只|份"
    if not counts_match(
        reply, units, intent.quantity, required=False, labels="数量|件数", multipliers=True
    ) or re.search(rf"(?:数量:?|件数:?)?(?:不是|并非|不为)(?:{NUMBER})(?:{units})", reply):
        return False
    if intent.color:
        colors = set(re.findall(r"[橙绿蓝紫红黄白黑灰粉棕青银金]色", reply))
        if colors != {intent.color} or re.search(
            rf"(?:不是|并非|未选|没选|没有选|没选择|没有选择|未选择){intent.color}", reply
        ):
            return False
    codes = re.findall(r"(?:优惠码|折扣码|满减码)(?:为|是)?:?([a-z0-9_-]+)", reply)
    codes.extend(re.findall(r"hike[a-z0-9_-]+", reply))
    return intent.kind != "coupon" or all(code == world.coupon.casefold() for code in codes)
