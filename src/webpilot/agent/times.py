"""Ground a single requested clock time after following an unambiguous named row.

No answer is selected here. Confidence depends on the link we just followed,
the new URL and heading, and one value with the requested field label in two
independent readings of the same page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from webpilot.agent.rows import condition_status, match_row, split_request
from webpilot.agent.timetable import WeekdayQuery, weekday_request
from webpilot.models import Action, Observation, Tool

_QUERY = re.compile(r"几点|何时|几时|什么时候|时间|时刻")
_OTHER_TASK = re.compile(
    r"提交|办理|买|购|下单|预约|预订|改签|取消|填写|输入|提醒|设置|登记|支付|比较|"
    r"分别|同时|一起|顺便|并且|还要|然后|之后|另外|其次|和|以及|或|清单|线路图|"
    r"价格|费用|多少|多久|早于|晚于|前后|明天|昨天|星期|周[一二三四五六日末]|时区|换算|"
    r"不要|别|禁止|并非|不是|附上|包括|列出|格式|中文数字|只写|只输出|只返回|只回答|[，,]"
)
# Distinguish directions. A page with one clock is not sufficient by itself.
_FIELDS = {
    "first": re.compile(r"首班|首趟|第一班|第一趟|最早一[班趟]"),
    "last": re.compile(r"末班|末趟|最后一[班趟]|最晚一[班趟]"),
    "open": re.compile(r"开门|开馆|开放|开园|开市|营业"),
    "begin": re.compile(r"开始|起始"),
    "service": re.compile(r"受理"),
    "admit": re.compile(r"入场"),
    "show": re.compile(r"开场"),
    "class_start": re.compile(r"开课|上课"),
    "class_end": re.compile(r"结课|下课"),
    "close": re.compile(r"关门|闭馆|闭园|闭市|结束|停止|截止|关闭|打烊|散场"),
    "depart": re.compile(r"出发|发车|开船|起飞|离港"),
    "arrive": re.compile(r"到达|抵达|到站|到港|落地"),
}
_FIELD_WORDS = re.compile("|".join(p.pattern for p in _FIELDS.values()))
_COMPLEMENTARY = (
    {"open", "close"},
    {"begin", "close"},
    {"show", "close"},
    {"class_start", "class_end"},
    {"depart", "arrive"},
    {"first", "last"},
)
_CLOCK = re.compile(r"(?<![\d:：])(?:[01]?[0-9]|2[0-3])[:：][0-5][0-9](?![\d:：])")
_PERIOD = re.compile(r"清晨|早上|今早|上午|中午|下午|晚上|今晚")
_HOURS = {
    "清晨": (4, 9),
    "早上": (4, 12),
    "今早": (4, 12),
    "上午": (5, 12),
    "中午": (11, 14),
    "下午": (12, 19),
    "晚上": (18, 24),
    "今晚": (18, 24),
}
_LINE = re.compile(r"([\u3400-\u9fff]{2,12})[\s:：]+(?:time: )?([0-9]{1,2}[:：][0-9]{2})")
_TIME_LIKE = re.compile(r"\d+\s*[:：]\s*\d+|\d+\s*[点时]")
_UNCERTAIN = re.compile(
    r"预计|暂定|往年|上次|原定|计划|参考|已改|改为|失效|过期|例外|特殊|待定|暂停|停运|停航|取消|休息|"
    r"前天|昨[天日]|明[天日]|后天|上周|下周|上月|下月|去年|历史|平日|周末|节假日|星期|周[一二三四五六日]"
)


def _field(text: str) -> str:
    fields = {key for key, pattern in _FIELDS.items() if pattern.search(text)}
    if "begin" in fields and fields & {"open", "service", "admit"}:
        fields.remove("begin")
    if fields in ({"depart", "first"}, {"depart", "last"}):
        fields.remove("depart")
    return next(iter(fields)) if len(fields) == 1 else ""


def _facts(text: str) -> list[tuple[str, str, str]]:
    """Accept adjacent label/value lines, never pair clocks by their global order."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    facts = []
    for i, line in enumerate(lines):
        if not _TIME_LIKE.search(line):
            continue
        fact = _LINE.fullmatch(line)
        if not fact and i:
            fact = _LINE.fullmatch(lines[i - 1] + " " + line)
        if not fact or not _CLOCK.fullmatch(fact[2]):
            return []
        label, clock = fact.groups()
        if _FIELD_WORDS.sub("", label.removeprefix("今日")) not in {"", "时间", "时刻"}:
            return []
        if not (kind := _field(label)):
            return []
        facts.append((kind, label, clock))
    if len(facts) == 2:
        distinct = {f[2].replace("：", ":").zfill(5) for f in facts}
        if {f[0] for f in facts} not in _COMPLEMENTARY or len(distinct) != 2:
            return []
    elif len(facts) != 1:
        return []
    return facts


@dataclass(frozen=True, slots=True)
class TimeQuery:
    location: str
    destination: str
    field: str
    period: str
    fallback: str

    def reminder(self, obs: Observation) -> str:
        if (
            not {"dom", "ax"}.issubset(obs.channels)
            or obs.truncated
            or obs.modal
            or obs.url != self.destination
            or len(obs.tabs) > 1
            or obs.unnumbered
            or len(obs.text) > 600
            or len(obs.ax) > 1200
            or (self.fallback and (self.fallback in obs.text or self.fallback in obs.ax))
            or _UNCERTAIN.search(obs.title + "\n" + obs.text)
            or any(e.role != "link" or e.sensitive for e in obs.elements)
        ):
            return ""
        if (
            self.location not in obs.text.splitlines()
            or f"heading: {self.location}" not in obs.ax.splitlines()
        ):
            return ""
        facts = _facts(obs.text)
        if not facts or _facts(obs.ax) != facts:
            return ""
        chosen = [fact for fact in facts if fact[0] == self.field]
        if len(chosen) != 1:
            return ""
        _, label, value = chosen[0]
        if self.period:
            start, end = _HOURS[self.period]
            if not start <= int(value[:-3]) < end:
                return ""
        return (
            f"已打开“{self.location}”的详情。页面原文“{label} {value}”。"
            "请核对是否为用户问的时刻。若是，用 finish 只回答该时刻，保留数字与冒号。"
            "无需填表，不补充推断出来的状态。"
        )


def followed_time_link(
    goal: str, obs: Observation, action: Action
) -> TimeQuery | WeekdayQuery | None:
    if action.tool != Tool.CLICK or len(obs.tabs) > 1:
        return None
    el = obs.element(action.target)
    if not el or el.role != "link" or not el.href or el.href == obs.url:
        return None
    if not (row := match_row(goal, obs)) or row.target != el.id:
        return None
    if weekday := weekday_request(goal, row.phrase, el.href):
        return weekday
    # Look only at the primary question; the status in a conditional fallback
    # may itself contain words such as “停止” or “开放”.
    primary, tail = split_request(goal)
    fallback = condition_status(tail, row.phrase)
    if tail and (not fallback or fallback in el.context):
        return None
    question = primary.replace(row.phrase, "")
    if not _QUERY.search(question) or _OTHER_TASK.search(question) or _UNCERTAIN.search(question):
        return None
    field = _field(question)
    if not field:
        return None
    periods = _PERIOD.findall(question)
    if len(periods) > 1:
        return None
    return TimeQuery(row.phrase, el.href, field, periods[0] if periods else "", fallback)
