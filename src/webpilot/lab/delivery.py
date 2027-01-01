"""Public instructions for the store's read-only delivery lookup."""

from __future__ import annotations

import re
from typing import Literal

DeliveryField = Literal["state", "date", "pickup"]
LABELS: dict[DeliveryField, str] = {"state": "物流状态", "date": "预计送达", "pickup": "取件码"}
BASIC: tuple[DeliveryField, ...] = ("state", "date")
ALL: tuple[DeliveryField, ...] = (*BASIC, "pickup")

# A mention is not permission to fetch a record. Only complete, affirmative
# requests bind the one identifier to a set of fields.
MENTION = re.compile(r"QY[-‐‑–—−]?\d", re.I | re.ASCII)
_HEADER = re.compile(
    r"^(?:麻烦|请)?(?:帮忙|帮我|给我|我想|想)?"
    r"(?P<verb>(?:只|仅|就)?(?:查询|查一下|查下|查查|查|看看|看一下|看下|看|"
    r"告诉我|给出|显示|知道|了解|核对|查看))?"
    r"(?:订单(?:编号|号)?)?:?(?P<number>QY-\d{4})(?P<detail>.*?)[。?!]?$",
    re.I | re.ASCII,
)
_WITHOUT_PICKUP = re.compile(
    r",?(?:请)?(?:别|不要|不用|无需|不需要|不必|不得|不允许|禁止|不)"
    r"(?:查询|查|看|含|包含|附上|回答|返回|给出|告诉我|显示|展示|提供|透露|发给我)?(?:取件码|提货码)$"
)
_FIELDS: dict[DeliveryField, re.Pattern[str]] = {
    "state": re.compile(
        r"(?:(?:当前|现在)?(?:物流|配送|运输|订单)?状态(?:是什么|如何)?|到哪(?:里|儿)?了?)"
    ),
    "date": re.compile(
        r"(?:(?:预计)?(?:到货|送达|送到)(?:日期|时间)?|日期|(?:预计)?(?:什么时候|哪天|几号)(?:到货|到达|送到|送达|到))"
    ),
    "pickup": re.compile(r"(?:取件码|提货码)(?:是多少|是什么)?"),
}


def lookup_scope(text: str) -> tuple[str, tuple[DeliveryField, ...]] | None:
    """Parse a normalized query. No exclusions can silently expand access."""
    match = _HEADER.fullmatch(text)
    if not match:
        return None
    number = match["number"].upper()
    detail, denied = _WITHOUT_PICKUP.subn("", match["detail"])
    detail = re.sub(r"^的", "", detail)
    if not detail or detail in {"物流", "物流信息", "物流情况"}:
        return (number, BASIC) if match["verb"] else None
    detail, asked = re.subn(
        r"^(?:(?:物流|物流信息|物流情况)?,)?(?:请)?(?:只|仅)?"
        r"(?:回答|告诉我|返回|显示|查|看|要|提供|给出):?",
        "",
        detail,
    )
    if (
        not match["verb"]
        and not asked
        and not re.search(r"是什么|是多少|如何|什么时候|哪|几号|[?]", text)
    ):
        return None
    fields: set[DeliveryField] = set()
    for part in re.split(r"、|,|和|以及|及|与", detail):
        field = next((name for name, pattern in _FIELDS.items() if pattern.fullmatch(part)), None)
        if not field or field in fields or (field == "pickup" and denied):
            return None
        fields.add(field)
    return number, tuple(field for field in ALL if field in fields)
