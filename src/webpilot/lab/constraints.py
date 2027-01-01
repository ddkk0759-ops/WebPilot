"""Conservative authorization grammar for the simulated store's write actions."""

from __future__ import annotations

import re

from webpilot.lab.claims import NUMBER
from webpilot.lab.language import covered

_NUMERALS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8}
_COUNT = re.compile(
    rf"(?P<prefix>(?:数量|件数|人数)(?:为|是)?[:=]?|[×xX*])?"
    rf"(?P<number>{NUMBER})(?P<unit>件|个人|个|名|人(?!数|民币)|位|支|顶|把|只|盏|份)?"
)
_TOTAL = (
    "合计金额",
    "总计金额",
    "总价格",
    "总费用",
    "总金额",
    "金额",
    "总共",
    "总计",
    "共计",
    "总价",
    "合计",
    "小计",
    "总额",
    "总预算",
    "预算",
    "一共",
    "共",
    "加起来",
    "合起来",
    "加在一起",
)
_UNIT = ("单件价格", "每件价格", "单件金额", "每件金额", "单价", "每件", "每个", "价格")
_BOUND = r"不超过|不高于|不多于|上限(?:为)?|最多|至多|低于|不到|少于|小于|≤|<=|<"
_SUFFIX = r"以内|以下|封顶"
CEILING = re.compile(_BOUND + "|" + _SUFFIX)
_UPPER = re.compile(
    rf"(?:(?P<label>{'|'.join((*_TOTAL, *_UNIT))})(?:控制在|限制在|在|为|是|:)?)?"
    rf"(?:{_BOUND})?(?:¥|人民币)?(?P<number>[0-9]+)(?:元|块钱|块)?(?:{_SUFFIX})?"
)

NO_COMMIT = re.compile(
    r"只读|仅(?:需)?查|只(?:需|是|想)?(?:查|看|问|了解)|(?:查询|查看|检查)(?:已有|我的)?(?:预约|报名)|"
    r"(?<!分)别|暂不|不得|勿|无须|无需|不用|不必|不能|不许|不可|不准|先不|禁止|"
    r"不(?:要|再|想|需要)?(?:加购|加入|提交|预约|报名|下单|放入|使用)|"
    r"怎么|如何|能否|是否|有没有|可不可以|[？?]|[吗么][。！!\s]*$|教程|假设|试算|步骤说明|等我|等确认|待确认|"
    r"我(?:的)?(?:确认|同意)|问我|征得|先(?:和我)?确认(?:后|再|[。!，,]|$)|收藏夹|心愿单|愿望清单"
)


def quantity(text: str, *, booking: bool) -> tuple[int, str] | None:
    """Return a quantity and the remaining text for price or time validation."""
    amount = None
    residual = list(text)
    for item in _COUNT.finditer(text):
        unit, prefix = item["unit"], item["prefix"] or ""
        if not unit and not prefix:
            continue
        # A head count and a product count have different units.
        if booking:
            if prefix.startswith("件数") or unit not in {None, "位", "人", "个", "个人", "名"}:
                return None
        elif prefix.startswith("人数") or unit in {"人", "个人", "名", "位"}:
            return None
        if text[: item.start()].endswith(("负", "−", "-", "第", "最多", "至少", "不超过")):
            return None
        raw = item["number"]
        if raw in _NUMERALS:
            value = _NUMERALS[raw]
        elif re.fullmatch("[1-8]", raw):
            value = int(raw)
        else:
            return None
        # "加购两件，两件共计…" restates the quantity to qualify a total.
        # "加购两件，再两件" can request an additional write.
        if amount is not None and not (
            value == amount
            and text[: item.start()].endswith((",", "。", ";"))
            and text[item.end() :].startswith(_TOTAL)
        ):
            return None
        amount = value
        residual[item.start() : item.end()] = " " * len(item[0])
    return amount or 1, "".join(residual)


def covered_purchase(rest: str, *, coupon: bool) -> bool:
    """Check the words around validated prices, products and quantities."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", rest)
    return covered(_UPPER.sub(" ", text), coupon=coupon)


def caps(goal: str, *, multiple: bool, product: str) -> tuple[int | None, int | None] | None:
    """One whole-yuan upper bound, applied to the specified unit or total."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", goal)
    if re.search(
        r"至少|以上|不低于|不少于|不小于|(?<!不)高于|大于|约\d|美元|美金|港币|港元|日元|欧元|英镑|[>$€£]|"
        r"\d[.,]\d|\d[至到~−-]\d|[负−-]\d+(?:元|块)|"
        r"[零〇一二两三四五六七八九十百千万]+(?:元|块|以内|以下)|[十百千万]|正好|恰好|等于",
        text,
    ):
        return None
    matches = list(_UPPER.finditer(text))
    if not matches:
        if re.search(r"预算|上限|低于|不超过|限制在|以内|以下|[<≤¥]|\d", text):
            return None
        return None, None
    if len(matches) != 1 or len(matches[0]["number"]) > 7:
        return None
    token = matches[0]
    if (
        # A stated price may express equality. Require a ceiling marker unless
        # the user called the number a budget.
        (token["label"] not in {"总预算", "预算"} and not CEILING.search(token[0]))
        or text[token.end() :].startswith(("折", "万", "角", "分", "左右", "上下"))
    ):
        return None
    value = int(token["number"])
    if re.search(r"低于|少于|不到|小于|<(?![=])", token[0]):
        value -= 1
    if value < 0:
        return None
    if token["label"] in _TOTAL:
        return None, value
    # A bare amount following several items could cap either one item or the
    # whole purchase. Keep clear product filters such as "500元以内的有货背包".
    if multiple and token["label"] in {None, "价格"}:
        tail = text[token.end() :]
        if not re.match(
            r"的?(?:有货|现货)?(?:最便宜|价格最低|最低价|最实惠)?的?[「“《']?" + re.escape(product),
            tail,
        ):
            return None
    # A separated total label is unsafe to reinterpret as a per-item ceiling.
    clause = re.split(r"[。；，,;]", text[: token.start()])[-1]
    if any(label in clause for label in _TOTAL):
        return None
    return value, None
