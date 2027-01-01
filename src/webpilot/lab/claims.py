"""Small, conservative readers for explicit claims on the Chinese demo site.

These readers compare individual fields with a receipt. They never infer a
missing field from a coincidentally matching number in the rest of the reply.
"""

from __future__ import annotations

import re
import unicodedata
from enum import StrEnum

SUBTOTAL = "小计|合计|总价|商品总额|商品总金额"
UNIT_PRICE = r"单价|售价|每(?:件|支|顶|盏|把|个)(?:价格)?(?=[:=为是¥人\d零一二两三四五六七八九十])"
DISCOUNT = r"减免|节省|省下|省(?=了|共|[:¥]|[\d零一二两三四五六七八九十])|优惠(?!码|券|活动|政策)|折扣(?!码|券)|立减|抵扣"
PAYABLE = "应付|实付|需付|支付|折后价|到手价"
CHINESE_DIGITS = "零一二三四五六七八九"
CHINESE_NUMBER = "[零〇一二两三四五六七八九十百千万]+"
NUMBER = rf"[0-9]+(?:\.[0-9]+)?|{CHINESE_NUMBER}"
_FORMAL_YUAN = str.maketrans(
    "壹贰叁肆伍陆柒捌玖拾佰仟萬圓圆貳參陸", "一二三四五六七八九十百千万元元二三六"
)


class Claim(StrEnum):
    MISSING = "missing"
    UNCLEAR = "unclear"
    CONFLICT = "conflict"
    MATCH = "match"


def chinese_integer(number: int) -> str:
    """Canonical readings for the lab's integer quantities and yuan (0–9999)."""
    if not 0 <= number <= 9999:
        raise ValueError("仅支持四位数以内的中文数字")
    if not number:
        return "零"
    result = ""
    gap = False
    for place, unit in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        digit, number = divmod(number, place)
        if not digit:
            gap = bool(result)
            continue
        if gap:
            result += "零"
            gap = False
        if not (unit == "十" and digit == 1 and not result):
            result += CHINESE_DIGITS[digit]
        result += unit
    return result


def equal_number(raw: str, expected: int, *, money: bool = False) -> bool:
    if re.fullmatch(rf"{expected}" + (r"(?:\.0{1,2})?" if money else ""), raw):
        return True
    if not 0 <= expected <= 9999:
        return False
    # Accept 两件 and 两百, but not non-canonical strings such as 一百两 or 一百二.
    raw = raw.replace("〇", "零")
    if raw == "两":
        raw = "二"
    raw = re.sub(r"两(?=[百千])", "二", raw)
    return raw == chinese_integer(expected)


_AMOUNT = re.compile(
    r"(?:金额|数额)?[:=]?(?:共计|合计|只有|仅为|一共|总共|为|是|共|了)?[:=]?"
    r"(?:人民币|CNY|RMB)?(?P<sign>[−-]?¥?[−-]?)"
    rf"(?P<number>{NUMBER})(?:人民币|元整|元|块钱|块|CNY|RMB)?",
    re.I,
)
_NEGATED = re.compile(
    r"(?:金额|数额)?:?(?:并非|不是|不为|不等于|不足|超过|大于|小于|约|大约|不到|至少|至多|[<>负])"
)
# Reject partial matches, foreign units, alternative amounts and ranges.
_NON_YUAN = re.compile(
    r"(?:[\da-z%¥$€£万千百十角分点折亿件人位元]|美元|美金|港元|港币|欧元|日元|英镑|韩元"
    r"|左右|以上|以下|上下|[.,]\d|[零一两二三四五六七八九十\d]+[角分]"
    r"|(?:或(?:者)?|至|到|[~−-])(?:¥|人民币)?[\d零一两二三四五六七八九十])",
    re.I,
)


def amount_claim(answer: str, label: str, expected: int, *, reduction: bool = False) -> Claim:
    """Classify every mention of a field, including repetitions and negations."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", answer))
    text = re.sub(r"(?<![零壹贰叁肆伍陆柒捌玖拾佰仟])壹拾", "拾", text).translate(_FORMAL_YUAN)
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    status = Claim.MISSING
    consumed = 0
    for field in re.finditer(label, text):
        if field.start() < consumed:
            continue
        rest = text[field.end() :]
        if _NEGATED.match(rest) or text[: field.start()].endswith(("不是", "并非", "没有")):
            return Claim.CONFLICT
        match = _AMOUNT.match(rest)
        if not match:
            status = Claim.UNCLEAR
            continue
        sign = match["sign"].replace("¥", "")
        if (
            len(sign) > int(reduction)
            or not equal_number(match["number"], expected, money=True)
            or _NON_YUAN.match(rest[match.end() :])
        ):
            return Claim.CONFLICT
        consumed = field.end() + match.end()
        if status != Claim.UNCLEAR:
            status = Claim.MATCH
    return status


def counts_match(
    text: str,
    units: str,
    expected: int,
    *,
    required: bool,
    labels: str = "",
    multipliers: bool = False,
) -> bool:
    """A bare number is meaningful only with its unit or a quantity field."""
    pattern = rf"(?<![\d.])([−-]?(?:{NUMBER}))(?:{units})"
    claims = re.findall(pattern, text)
    if labels:
        field = rf"(?:{labels})(?:为|是|共计|共)?[:=]?([−-]?(?:{NUMBER}))"
        claims.extend(re.findall(field, text))
    if multipliers:
        claims.extend(re.findall(rf"(?<![\da-z元])(?:×|x|\*)([−-]?(?:{NUMBER}))", text))
    return (not required or bool(claims)) and all(equal_number(n, expected) for n in claims)
