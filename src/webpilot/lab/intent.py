"""A small, auditable Chinese grammar for the no-model demonstration policy."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

from pydantic import Field

from webpilot.lab.constraints import CEILING, NO_COMMIT, caps, covered_purchase, quantity
from webpilot.lab.delivery import ALL, BASIC, MENTION, DeliveryField, lookup_scope
from webpilot.lab.scenarios import SCENARIOS
from webpilot.lab.slots import booking_slots, changes_booking, missing_backup, separate_time
from webpilot.models import RunRequest, Schema


class Intent(Schema):
    kind: Literal["order", "compare", "quote", "bag", "cheapest", "coupon", "booking"]
    products: tuple[str, ...] = ()
    quantity: int = 1
    color: str = ""
    order: str = ""
    order_fields: tuple[DeliveryField, ...] = Field(default=(), exclude_if=lambda v: not v)
    limit: int | None = None
    total_limit: int | None = None
    first: str = ""
    backup: str = ""

    @property
    def delivery(self) -> tuple[DeliveryField, ...]:
        return (self.order_fields or BASIC) if self.kind == "order" else ()

    def within_budget(self, price: int) -> bool:
        return (
            price > 0
            and (self.limit is None or price <= self.limit)
            and (self.total_limit is None or price * self.quantity <= self.total_limit)
        )


# These fixed task specifications belong to the independent evaluator.
# They do not depend on an agent's inferred parameters.
EXPECTED = {
    "backpack": Intent(kind="cheapest", quantity=2, limit=500),
    "color": Intent(kind="bag", products=("云岫轻量帐篷",), color="橙色"),
    "tracking": Intent(kind="order", order="QY-1042", order_fields=ALL),
    "coupon": Intent(kind="coupon", products=("岩脊登山杖",), quantity=2),
    "booking": Intent(kind="booking", quantity=2, first="周六 19:00", backup="周日 19:00"),
    "compare": Intent(kind="compare", products=("云杉日行包", "砾石徒步包")),
    "lantern": Intent(kind="bag", products=("晨光露营灯",)),
    "blue": Intent(kind="bag", products=("云岫轻量帐篷",), color="蓝色", quantity=2),
}
# Product vocabulary is public. No price, availability, stock position or answer is stored here.
PRODUCTS = re.compile(
    "云杉日行包|砾石徒步包|云岫轻量帐篷|晨光露营灯|岩脊登山杖|青湖水壶|蕨谷越野包|高原重装包|流岚旅行包"
)
COLOR = re.compile(r"[橙蓝绿紫]色")
ADD = re.compile(r"加[入购到]|放[入进到]|添加|装入")
_RESERVE = re.compile(r"预约|报名")
_REDEEM = re.compile(r"使用|应用|抵扣|兑换|用券|用(?:该|此|优惠|折扣|满减)码")
_WRITES = re.compile("|".join((ADD.pattern, _RESERVE.pattern, _REDEEM.pattern)))
_INFORMATION = re.compile(r"告诉我|说明|展示|解释|告知|回答|给出|写出|查看|检查|核对")
_REPORT = re.compile(r"告诉我|告知|回答|给出|写出|说出|报告|返回给我|显示|说明|展示|解释")
_READ_BACK = re.compile(_REPORT.pattern + r"|查看|检查|核对|确认")
_UNFILLED = re.compile(
    r"(?P<label>数量|件数|人数|单价|价格|价钱|小计|合计|总计|总价|总额|金额|预算|场次|时间)"
    r"(?:为|是)?[:=]?$"
)
_PAST = re.compile(r"(?<!谢谢)了(?=$|再|请|并|给|查看|确认|核对|告诉我|回答)|(?:成功|完成)$")
_TRAILING = re.compile(r"(?:[并且和与及才则就再后]|接着|[,，。;!]确认)[,，。.;!、:]*$")
_CLAUSE = re.compile(r"[,，。.;!、]+")
_QUOTED = re.compile(r"""[“‘「『《"']([^”’」』》"']+)[”’」』》"']""")
_QUERY_START = re.compile(rf"(?:{_INFORMATION.pattern})[,。;!、]+")
_ALREADY = re.compile(r"(?:到|到?购物[车袋])?(?:了|过|的)|成功")
_LOOKUP = re.compile(r"会员指南|(?:获取|查找|查到|查|记下)(?:优惠|折扣|满减)码")
_SELF_CONFIRM = re.compile(r"我(?:还|再|自己)?(?:需要|要|想|来|先)?确认")
_NOUN = re.compile(
    r"的(?:说明|教程|流程|条件|方法|步骤|规则|详情|价钱|价格(?!最低)|单价|小计|合计|总价|金额|"
    r"费用|商品名|名称|数量|人数|时间|折后价|应付|减免)"
)
_CONDITION = re.compile(r"如果|若|只要|只在")
_QUOTE_COUNT = r"[1-8一二两三四五六七八](?:件|个|支|顶|把|只|盏)"
_QUOTE = re.compile(
    r"^(?:请|麻烦)?(?:帮我|我想|想)?"
    r"(?:(?P<quote>只查价|仅查价|查价|询价|试算|估算):?|"
    r"(?:查一下|查询|查下|看看|看下|看一下|算算|算一下|告诉我|知道))?"
    rf"(?P<before>{_QUOTE_COUNT})?(?P<name>{PRODUCTS.pattern})(?P<after>{_QUOTE_COUNT})?"
    r"(?P<question>(?:的)?(?:单价|总价|价钱|价格|(?:一共|合计|总共|要)?多少钱))?"
    r"(?:,(?P<cap>(?:单价|合计|总价|预算)(?:不超过|不高于|低于|至多|最多|<=|≤|<)?"
    r"[0-9]{1,7}元(?:以内|以下)?))?(?:,(?:不要|不用)加购)?[。?]?$"
)


def _quote_goal(goal: str) -> Intent | None:
    """Recognize a complete read-only price request, never a substring of a purchase."""
    goal = re.sub(rf"「({PRODUCTS.pattern})」|“({PRODUCTS.pattern})”", r"\1\2", goal)
    match = _QUOTE.fullmatch(goal)
    if (
        not match
        or not (match["quote"] or match["question"])
        or (match["before"] and match["after"])
    ):
        return None
    count = quantity(match["before"] or match["after"] or "", booking=False)
    if not count:
        return None
    limits = caps(match["cap"] or "", multiple=count[0] > 1, product=match["name"])
    if limits is None:
        return None
    return Intent(
        kind="quote",
        products=(match["name"],),
        quantity=count[0],
        limit=limits[0],
        total_limit=limits[1],
    )


def _incomplete_purchase(text: str) -> bool:
    """A condition can be in another clause, including after the action."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    for marker in _CONDITION.finditer(text):
        condition = re.split(r"[,。;!]|才|则|就", text[marker.end() :], maxsplit=1)[0]
        if first := _WRITES.search(condition):
            condition = condition[: first.start()]
        if ("有货" in condition or "现货" in condition) and not re.search(
            r"价格|单价|金额|总价|小计|合计|数量", condition
        ):
            continue
        if not CEILING.search(condition) or not re.search(r"[0-9]", condition):
            return True
    return False


def _context_issue(before: str, tail: str) -> str:
    """Do not convert reports of past actions or half-written fields into fresh orders."""
    if _REPORT.search(before) or re.search(rf"(?:首先|先)(?:{_REPORT.pattern})", tail):
        return "你要求先得到答复。任务不会在给出答复前提交。需要了解价格时可先用“只查价”。"
    if _TRAILING.search(tail) or "先确认" in tail:
        return "确认条件或后续要求没有写完。请补全指令，本次不会提交。"
    for clause in _CLAUSE.split(before):
        if (blank := _UNFILLED.search(clause)) and not _READ_BACK.search(clause):
            return f"“{blank['label']}”没有写完。请先补充要求，本次不会提交。"
    reporting = False
    for clause in _CLAUSE.split(tail):
        if not clause:
            continue
        # “加购两件水壶了” describes the object before the aspect marker.
        # “预约成功后告诉我” describes the desired report after an explicit action.
        if (past := _PAST.search(clause)) and not _READ_BACK.search(clause[: past.start()]):
            return "这句话可能描述已有操作。请先核对原来的购物袋或预约，本次不会再次提交。"
        if _WRITES.search(clause):
            reporting = False
        if _READ_BACK.search(clause):
            reporting = True
        # Bare labels need a value. Keep lists such as “回答场次、人数” intact.
        if not reporting and (blank := _UNFILLED.search(clause)):
            return (
                f"“{blank['label']}”没有写完。请补充数值或明确要求查看这个字段，不会按默认值提交。"
            )
    return ""


def permission_issue(text: str) -> str:
    """Reasons to decline a fresh write, shared with preview. Text is normalized."""
    reserve = _RESERVE.search(text)
    add = ADD.search(text)
    first = _WRITES.search(text)
    if not first:
        return ""
    before = text[: first.start()]
    if "确认" in before:
        return "指令中有确认条件，无法确定现在可以提交。请先核对已有记录。"
    if any(_WRITES.search(quote[1]) for quote in _QUOTED.finditer(text)):
        return "引号里的操作可能只是引用。可以给商品名加引号，引用整条操作不会提交。"
    if reserve and changes_booking(text):
        return "实验商城不能修改已有预约。只有明确指定首选和满员时的备选，才会尝试改约。"
    if _SELF_CONFIRM.search(text):
        return "指令里保留了你的确认步骤。在你明确允许操作前，商城不会提交。"
    if _QUERY_START.search(before) or describes_write(text):
        return "提问和查看操作说明不代表允许提交。可在示例里查看支持的任务。"
    if _ALREADY.match(text, first.end()) or (
        reserve and re.match(r"[,。;!、]", text[reserve.end() :]) and "观星" in before
    ):
        return "这句话可能描述已有操作。核对已有购物袋或预约时不会重复加购或预约。"
    tail = text[first.end() :]
    for noun in _NOUN.finditer(tail):
        if not _INFORMATION.search(tail[: noun.start()]):
            return "这句话可能只想了解价格或操作说明。当前按只读请求处理，不会加购、用券或预约。"
    if reserve and missing_backup(text):
        return "提到满员或备选，但没有写明另一个场次。请补充备选日期，或只写要预约的场次。"
    if add:
        if _incomplete_purchase(text):
            return "加购条件没有写完。请明确是否要求有货，或写出单价或合计的金额上限。"
        if PRODUCTS.search(text) and "背包" in PRODUCTS.sub("", text):
            return "一次只能加购一种商品。指令还提到了背包，不会只执行其中一部分。"
        if re.search(r"优惠码|折扣码|满减码", text):
            lookup, redeem = _LOOKUP.search(text), _REDEEM.search(text)
            if (lookup and lookup.start() > add.start()) or (
                redeem and redeem.start() < add.start()
            ):
                return "请求的用券顺序无法执行。商城支持先查优惠码，再加购，最后在购物袋里用券。"
    return _context_issue(before, tail)


def describes_write(text: str) -> bool:
    """Distinguish asking about an action from requesting it and then a report."""
    for clause in re.split(r"[,。;!]|然后|接着|再将|再把|并且", text):
        for verb in _WRITES.finditer(clause):
            prefix = clause[: verb.start()]
            if _INFORMATION.search(prefix):
                return True
            conditional = re.search(r"(?:如果|若|只要)(.*)$", prefix)
            if (
                conditional
                and not CEILING.search(conditional[1])
                and not re.search(r"有货|现货|满员|已满|没票|没名额|没位置", conditional[1])
            ):
                return True
    return False


def mentions_order(goal: str) -> bool:
    return bool(MENTION.search(re.sub(r"\s+", "", unicodedata.normalize("NFKC", goal))))


def parse_goal(goal: str) -> Intent | None:
    """Understand only documented lab commands. Unknown tasks stay unverified."""
    goal = re.sub(r"\s+", "", separate_time(unicodedata.normalize("NFKC", goal)))
    if MENTION.search(goal):
        if scope := lookup_scope(goal):
            number, fields = scope
            return Intent(
                kind="order", order=number, order_fields=() if fields == BASIC else fields
            )
        return None
    if quote := _quote_goal(goal):
        return quote
    if re.search(
        r"不要|禁止|取消|移除|结账|付款|支付|删除|改为\d+件|下单|发票|退货|"
        r"(?:[−-]|第|负)\s*[\d一二两三四五六七八九十]+\s*(?:件|个|名|人|位|支|顶|把|只|盏|份)|"
        r"[\d一二两三四五六七八九十]+\s*(?:到|至|或|[~-])\s*[\d一二两三四五六七八九十]+\s*(?:件|个|名|人|位|支|顶|把|只|盏|份)",
        goal,
    ):
        return None
    products = tuple(dict.fromkeys(PRODUCTS.findall(goal)))
    bag = bool(re.search(r"购物[车袋]|加购", goal))
    booking = "观星" in goal and ("预约" in goal or "报名" in goal)
    if (booking or bag) and (NO_COMMIT.search(goal) or permission_issue(goal)):
        return None
    parsed = quantity(
        re.sub(r"(?:周|星期)[六日天]", r"\g<0> ", goal) if booking else goal,
        booking=booking,
    )
    if not parsed:
        return None
    qty, rest = parsed
    if booking:
        if qty > 3 or bag or re.search(r"查|看看|规则|流程|情况|记录|有空|能不能|询问", goal):
            return None
        times = booking_slots(rest.strip())
        if not times:
            return None
        return Intent(
            kind="booking",
            quantity=qty,
            first=times[0],
            backup=times[1] if len(times) > 1 else "",
        )
    if not bag and len(products) == 2 and re.search(r"净重|重量|几克|更轻|较轻|哪个轻", goal):
        return Intent(kind="compare", products=products)
    if not bag or len(ADD.findall(goal)) != 1:
        return None
    coupon = bool(re.search(r"优惠码|折扣码|满减码", goal))
    if len(PRODUCTS.findall(goal)) > 1 or not covered_purchase(
        PRODUCTS.sub(" ", rest), coupon=coupon
    ):
        return None
    limits = caps(rest, multiple=qty > 1, product=products[0] if products else "背包")
    if limits is None:
        return None
    limit, total = limits
    if qty == 1 and total is not None:
        limit, total = total, None
    if re.search(r"[红黄白黑灰粉棕青银金]色|[a-zA-Z]{2,}|[或与及]另一", goal):
        return None
    if "背包" in goal and re.search(r"最便宜|价格最低|最低价|最实惠", goal):
        if (
            products
            or COLOR.search(goal)
            or re.search(r"优惠码|折扣码|满减码|至少|以上|不低于", goal)
        ):
            return None
        return Intent(kind="cheapest", quantity=qty, limit=limit, total_limit=total)
    if len(products) == 1:
        colors = set(COLOR.findall(goal))
        tent = "帐篷" in products[0]
        if len(colors) != int(tent):
            return None
        if coupon and not _REDEEM.search(goal):
            return None
        return Intent(
            kind="coupon" if coupon else "bag",
            products=products,
            quantity=qty,
            limit=limit,
            total_limit=total,
            color=next(iter(colors), ""),
        )
    return None


def prepare_request(request: RunRequest) -> RunRequest:
    if request.scenario:
        if request.scenario not in SCENARIOS:
            raise ValueError("未知的实验任务")
        goal = SCENARIOS[request.scenario].goal
        if request.goal and request.goal != goal:
            raise ValueError("预置任务与自定义目标不一致，请清除预置任务编号")
        return request.model_copy(update={"goal": goal})
    if not request.start_url:
        if mentions_order(request.goal) and parse_goal(request.goal) is None:
            raise ValueError("未发起订单查询。请明确要求查询一笔订单，并写出需要的字段。")
        for case in SCENARIOS.values():
            if request.goal == case.goal:
                return request.model_copy(update={"scenario": case.id})
    return request
