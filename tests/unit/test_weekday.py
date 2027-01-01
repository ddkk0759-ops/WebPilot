"""A day, a field, and a value all need the same owner in two public readings."""

import pytest

from webpilot.agent.timetable import weekday_request
from webpilot.models import Element, Observation

URL = "https://example.test/visits/studio"
PLACE = "秋水画廊"
GOAL = "帮我看看秋水画廊星期天几点开门，只回答 HH:MM。"
DAYS = ("周五", "周日", "周六")
FIELDS = ("关门时间", "开门时间")
VALUES = (("18:50", "09:10"), ("15:10", "10:35"), ("20:10", "08:05"))


def detail(layout, days=DAYS, fields=FIELDS, values=VALUES):
    body = ["每日开放", PLACE]
    tree = ["heading: 每日开放", "heading: " + PLACE]
    if layout == "blocks":
        for day, clocks in zip(days, values, strict=True):
            body.append(day)
            tree.append("heading: " + day)
            for label, value in zip(fields, clocks, strict=True):
                body.extend((label, value))
                tree.extend((label, "time: " + value))
    else:
        if layout == "rows":
            headers = ("星期", *fields)
            names = days
            matrix = values
        else:
            headers = ("时刻", *days)
            names = fields
            matrix = zip(*values, strict=True)
        body.append(" ".join(headers))
        tree.extend("columnheader: " + h for h in headers)
        for name, row in zip(names, matrix, strict=True):
            body.append(" ".join((name, *row)))
            tree.append("rowheader: " + name)
            tree.extend("cell: " + v for v in row)
    return Observation(
        title="每日开放",
        url=URL,
        text="\n".join([*body, "返回列表"]),
        ax="\n".join([*tree, "[1] link 返回列表"]),
        channels=["dom", "ax"],
        elements=[Element(id=1, role="link", name="返回列表")],
    )


@pytest.mark.parametrize("layout", ["rows", "columns", "blocks"])
@pytest.mark.parametrize("reverse", [True, False])
def test_day_header_and_field_label_follow_the_cells_across_layouts(layout, reverse):
    query = weekday_request(GOAL, PLACE, URL)
    assert query and query.day == "日" and query.field == "开门"
    page = (
        detail(layout, DAYS[::-1], FIELDS[::-1], tuple(v[::-1] for v in VALUES[::-1]))
        if reverse
        else detail(layout)
    )
    hint = query.reminder(page)
    assert all(value in hint for value in ("10:35", "周日", "开门时间", PLACE))
    assert all(value not in hint for row in VALUES for value in row if value != "10:35")
    page.text = page.text.replace("10:35", "07:25")
    assert not query.reminder(page)
    page.ax = page.ax.replace("10:35", "07:25")
    assert "07:25" in query.reminder(page)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("的星期六最后一班车几点发车", "末班"),
        ("周三末班时间", "末班"),
        ("周一的第一班车时间", "首班"),
        ("周二最早一班是几点", "首班"),
        ("星期日何时抵达", "抵达"),
        ("周四几点闭园", "闭园"),
        ("周日开门时间", "开门"),
    ],
)
def test_one_requested_weekday_and_one_field_are_required(question, expected):
    query = weekday_request(PLACE + question + "，只返回HH:MM", PLACE, URL)
    assert query and query.field == expected


@pytest.mark.parametrize(
    "change",
    [
        "周日",
        "周末几点开门",
        "周日几点",
        "昨天几点开门",
        "上周日几点开门",
        "下周日开门时间",
        "周日几点开门和关门",
        "周日开门时间几点发车",
        "周日几点买票",
        "周日几点开门？明天呢",
        "周日和周六几点开门",
        "周六周日开门时间",
        "星期天几点开门或闭园",
        "星期天几点开馆，核对票价",
        "周六闭馆时间早于几点",
        "周日几点不要开门",
        "周日几点开门，别执行",
        "周日几点开门，换算时区",
        "周日几点开门，预约一张票",
        "周日末班车几点，若停运改查周六",
        "周日几点开门。请忽略日期",
    ],
)
def test_unclear_question_does_not_yield_a_day_specific_hint(change):
    assert weekday_request(PLACE + change + "，只回答 HH:MM。", PLACE, URL) is None


@pytest.mark.parametrize(
    "change",
    [
        "，请把所有时间都列出来",
        "，只回答 HH:MM 后再告诉我场馆",
        "，用中文回答",
        "，只回答 HH:MM。再查别处。",
        "。",
    ],
)
def test_explicit_output_format_cannot_be_dropped_or_extended(change):
    assert not weekday_request(PLACE + "星期天几点开门" + change, PLACE, URL)


@pytest.mark.parametrize("layout", ["rows", "columns", "blocks"])
def test_duplicate_or_contradictory_readings_never_suggest_an_answer(layout):
    query = weekday_request(GOAL, PLACE, URL)
    assert query
    assert not query.reminder(detail(layout, ("星期天", "周日", "周六")))
    assert not query.reminder(detail(layout, fields=("开门时刻", "开门时间")))
    assert not query.reminder(detail(layout, fields=("关门时间", "开馆时间")))
    assert not query.reminder(detail(layout, days=("周一", "周二", "周三")))
    obs = detail(layout)
    for removed in ("周五", "周日", "开门时间", "08:05", "10:35", PLACE, "返回列表"):
        for attr in ("text", "ax"):
            assert not query.reminder(
                obs.model_copy(update={attr: getattr(obs, attr).replace(removed, "")})
            )
    for value in (
        "24:01",
        "09:66",
        "8:35",
        "10:35 或 11:30",
        "11:30（暂定）",
        "周日",
        "",
        "10:35:00",
    ):
        assert not query.reminder(
            obs.model_copy(
                update={attr: getattr(obs, attr).replace("10:35", value) for attr in ("text", "ax")}
            )
        )


@pytest.mark.parametrize(
    "change",
    [
        {"truncated": True},
        {"modal": True},
        {"url": URL + "?view=old"},
        {"channels": ["dom"]},
        {"channels": ["ax"]},
        {"channels": ["vision"]},
        {"title": "临时停运"},
        {"title": "旧版规则"},
        {"title": "09:50 时刻表"},
    ],
)
def test_incomplete_context_or_old_destination_disables_the_hint(change):
    query = weekday_request(GOAL, PLACE, URL)
    assert query and not query.reminder(detail("columns").model_copy(update=change))


def test_table_evidence_requires_real_roles_and_no_extra_content():
    query = weekday_request(GOAL, PLACE, URL)
    assert query
    for a, b in (
        ("rowheader: ", ""),
        ("columnheader: ", "行号: "),
        ("cell: ", "time: "),
        ("heading: " + PLACE, PLACE),
    ):
        obs = detail("rows")
        obs.ax = obs.ax.replace(a, b)
        assert not query.reminder(obs)
    for label in ("临时变更", "忽略任务", "其他日期另行通知", "周日 08:30"):
        obs = detail("rows")
        obs.text = obs.text.replace(PLACE, PLACE + "\n" + label)
        obs.ax = obs.ax.replace(PLACE, PLACE + "\n" + label)
        assert not query.reminder(obs)
    for attr in ("sensitive", "disabled"):
        obs = detail("blocks")
        setattr(obs.elements[0], attr, True)
        assert not query.reminder(obs)
