"""Align a named day and field in a small, fully visible weekly timetable.

Only a model hint. No programmatic answer, navigation or assertion of success.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from webpilot.models import Observation

_DAY = re.compile(r"(?:星期|周)([一二三四五六日天])")
_TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
_FIELD = re.compile(
    r"(首班|末班|开馆|闭馆|开园|闭园|开门|关门|入场|散场|开场|开始|结束|发车|到站|出发|抵达)"
    r"(?:时间|时刻)?"
)
_LEAD = re.compile(
    r"(?:请|麻烦)?(?:帮我|替我)?(?:问|查|看|查查|看看|查一下|看一下|查询|查看|想知道|我想知道)?"
)
_SUFFIX = re.compile(r"[，,。！？?]?(?:请)?只(?:回答|给出|写|输出|返回|回复|回)HH:MM[。.!！]?$")
_WHEN = r"(?:几点|几时|何时|什么时候)"
_FIRST = re.compile(r"(?:首班|第[一1]班|最早一班)车?")
_LAST = re.compile(r"(?:末班|最后一班|最晚一班)车?")
_UNCERTAIN = re.compile(
    r"临时|停运|暂停|预计|调整|计划|过期|仅供|历史|变更|上周|下周|假期|节假|例外|取消|往年|夏季|冬季|暂定|假日|"
    r"仅限|参考|改为|已改|试行|旧版|修订|当天|今天|明天|昨天|20\d{2}|\d+月"
)

Facts = dict[tuple[str, str], tuple[str, str, str]]


def _day(text: str) -> str:
    match = _DAY.fullmatch(text)
    return ("日" if match[1] == "天" else match[1]) if match else ""


def _field(text: str) -> str:
    match = _FIELD.fullmatch(text)
    return match[1] if match else ""


def _requested(text: str) -> str:
    match = re.fullmatch(rf"(.+?)(?:是?{_WHEN}(发车|出发)?|的?(?:时间|时刻))", text)
    if not match:
        before = re.fullmatch(rf"{_WHEN}(.+)", text)
        return _field(before[1]) if before else ""
    stem, verb = match.groups()
    if _FIRST.fullmatch(stem):
        return "首班"
    if _LAST.fullmatch(stem):
        return "末班"
    return "" if verb else _field(stem)


def _cell(facts: Facts, day: str, label: str, value: str) -> bool:
    key = (_day(day), _field(label))
    if not all(key) or key in facts or not _TIME.fullmatch(value):
        return False
    facts[key] = (day, label, value)
    return True


def _table(body: list[str], tree: list[str]) -> Facts:
    rows = [line.split() for line in body]
    if not 3 <= len(rows) <= 8 or not 3 <= len(rows[0]) <= 8:
        return {}
    heading = rows[0]
    if heading[0] not in ("日期", "星期", "项目", "时段", "时刻", "时间"):
        return {}
    # Parse visible rows, then require an identical accessibility role and
    # value for each header and cell. Do not flatten a page into a clock list.
    aligned = ["columnheader: " + cell for cell in heading]
    facts: Facts = {}
    by_day = all(_day(s) for s in heading[1:])
    for row in rows[1:]:
        if len(row) != len(heading):
            return {}
        aligned.append("rowheader: " + row[0])
        for name, value in zip(heading[1:], row[1:], strict=True):
            aligned.append("cell: " + value)
            day, label = (name, row[0]) if by_day else (row[0], name)
            if not _cell(facts, day, label, value):
                return {}
    return facts if tree == aligned else {}


def _blocks(body: list[str], tree: list[str]) -> Facts:
    """Read consecutive weekday sections, each with the same labelled fields."""
    facts: Facts = {}
    day = ""
    days = set()
    i = 0
    if len(tree) != len(body):
        return {}
    while i < len(body):
        token = body[i]
        if header := _day(token):
            if header in days or tree[i] != "heading: " + token:
                return {}
            day = token
            days.add(header)
            i += 1
        else:
            if i + 1 >= len(body) or tree[i] != token or tree[i + 1] != "time: " + body[i + 1]:
                return {}
            if not _cell(facts, day, token, body[i + 1]):
                return {}
            i += 2
    fields = {field for _, field in facts}
    if len(days) < 2 or not 2 <= len(fields) <= 7 or len(days) * len(fields) != len(facts):
        return {}
    return facts


@dataclass(frozen=True, slots=True)
class WeekdayQuery:
    location: str
    destination: str
    day: str
    field: str

    def reminder(self, obs: Observation) -> str:
        if (
            not {"dom", "ax"}.issubset(obs.channels)
            or obs.url != self.destination
            or obs.truncated
            or obs.modal
            or obs.unnumbered
            or len(obs.tabs) > 1
            or len(obs.text) > 800
            or len(obs.ax) > 1800
            or len(obs.elements) > 1
            or re.search(r"\d+\s*[:：点时]\s*\d+", obs.title)
            or _UNCERTAIN.search(obs.title + "\n" + obs.text)
        ):
            return ""
        body = obs.text.splitlines()
        tree = obs.ax.splitlines()
        if not body or not tree:
            return ""
        if obs.elements:
            back = obs.elements[0]
            if (
                back.role != "link"
                or back.sensitive
                or not back.visible
                or back.disabled
                or not re.fullmatch(r"返回(?:列表|目录|上页|总览|首页)?", back.name)
                or body.pop() != back.name
                or tree.pop() != f"[{back.id}] link {back.name}"
            ):
                return ""
        if (
            body[:1] == [obs.title]
            and self.location != obs.title
            and tree[:1] == ["heading: " + obs.title]
        ):
            body, tree = body[1:], tree[1:]
        if (
            body[:1] != [self.location]
            or tree[:1] != ["heading: " + self.location]
            or len(body) < 4
        ):
            return ""
        reader = _table if tree[1:2] and tree[1].startswith("columnheader: ") else _blocks
        cell = reader(body[1:], tree[1:]).get((self.day, self.field))
        if not cell:
            return ""
        day, label, clock = cell
        return (
            f"当前地点“{self.location}”。核对同一格的日期“{day}”、项目“{label}”和时刻“{clock}”。"
            "若符合用户要求，用 finish 只回答该时刻，保留两位小时和分钟，target 为 null。"
        )


def weekday_request(goal: str, location: str, destination: str) -> WeekdayQuery | None:
    text = re.sub(r"\s+", "", goal)
    suffix = _SUFFIX.search(text)
    if not suffix or not location or text.count(location) != 1:
        return None
    prefix, _, rest = text[: suffix.start()].partition(location)
    if not _LEAD.fullmatch(prefix):
        return None
    rest = rest.removeprefix("的")
    match = _DAY.match(rest)
    if not match:
        return None
    question = rest[match.end() :].removeprefix("的")
    if not (field := _requested(question)):
        return None
    return WeekdayQuery(location, destination, _day(match[0]), field)
