"""Explicit times in the lab's Chinese booking instructions and receipts."""

from __future__ import annotations

import re

from webpilot.lab.claims import chinese_integer
from webpilot.lab.language import covered

_HOURS = {chinese_integer(n): n for n in range(24)} | {"两": 2}
_CLOCK = re.compile(
    r"(?<!\d)(?P<period>清晨|凌晨|早上?|上午|中午|下午|傍晚|晚上?)?"
    r"(?P<hour>\d{1,2}|[零一二两三四五六七八九十]{1,3})"
    r"(?:[:：](?P<minute>\d+)|[时点](?P<suffix>半|整|[\d零一两二三四五六七八九十]+分?)?)"
)


def separate_time(text: str) -> str:
    """Keep 19:00 and 2人 distinct before whitespace is removed."""
    return re.sub(r"(?<=[:：]\d\d)\s+(?=[\d一二两三]+\s*(?:人|名|位|个))", "，", text)


def clock_times(text: str) -> list[str]:
    """Normalize common times. Invalid mentions stay visible as a conflict."""
    result = []
    for token in _CLOCK.finditer(text):
        raw = token["hour"]
        hour = int(raw) if raw.isdecimal() else _HOURS.get(raw, -1)
        period = token["period"]
        if period:
            if not 1 <= hour <= 12:
                hour = -1
            elif period in {"下午", "傍晚", "晚", "晚上"} and hour != 12:
                hour += 12
            elif period == "凌晨" and hour == 12:
                hour = 0
        # The lab has only on-the-hour slots. An unsupported fraction must not
        # silently become :00, even when another time matches in the same reply.
        minute = token["minute"] or "00"
        if token["suffix"] not in {None, "整", "零分", "00分", "0分"} or len(minute) != 2:
            minute = "??"
        result.append(f"{hour:02}:{minute}")
    return result


_DAY = re.compile(r"(?:周|星期)([一二三四五六日天])")
_FALLBACK = re.compile(r"若满|如满|满员|已满|没(?:有)?(?:票|名额|位置)|备选|候选|其次|不行就")


def missing_backup(text: str) -> bool:
    return bool(_FALLBACK.search(text)) and len(_DAY.findall(text)) < 2


def changes_booking(text: str) -> bool:
    """Changing a prior reservation is distinct from naming a fallback."""
    if "改" not in text:
        return False
    days = list(_DAY.finditer(text))
    if len(days) != 2 or text.count("改") != 1:
        return True
    change = text.index("改")
    return not (
        days[0].end() <= change < days[1].start() and _FALLBACK.search(text[days[0].end() : change])
    )


def booking_slots(text: str) -> list[str]:
    """Do not guess a backup, an unsupported hour or a second booking."""
    days = list(_DAY.finditer(text))
    if (
        not days
        or len(days) > 2
        or missing_backup(text)
        or any(m[1] not in "六日天" for m in days)
        or changes_booking(text)
    ):
        return []
    if len(days) == 2:
        transition = text[days[0].end() : days[1].start()]
        if not _FALLBACK.search(transition):
            return []
    if re.search(r"未定|任意|下周|下星期|本月|日期|早上?|上午|凌晨|清晨|中午|晚上以前", text):
        return []
    without_days = re.sub(r"(?:周|星期)[六日天]", " ", text)
    if any(
        re.match("以?后|之?前|之后|延后|提前", without_days[token.end() :])
        for token in _CLOCK.finditer(without_days)
    ):
        return []
    if any(time != "19:00" for time in clock_times(without_days)):
        return []
    rest = _CLOCK.sub("", without_days)
    if re.search(
        r"\d|[点时][半整]|(?:周|星期).|[零一二两三四五六七八九十][点时]", rest
    ) or not covered(rest, booking=True):
        return []
    slots = ["周六 19:00" if day[1] == "六" else "周日 19:00" for day in days]
    return slots if len(set(slots)) == len(slots) else []
