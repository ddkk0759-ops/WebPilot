"""A clock is useful only if the requested person, field and page match."""

import pytest

from webpilot.agent.context import constraints
from webpilot.agent.memory import TraceMemory
from webpilot.agent.times import followed_time_link
from webpilot.models import Action, Decision, Element, Observation, Outcome, UnnumberedLabel

GOAL = "能帮我查一下青苔园上午几点开门吗？碰上临时闭园就直接回答“临时闭园”。"
LINK = "https://visit.test/sites/13"
CLICK = Action(tool="click", target=1)


def listing():
    return Observation(
        url="https://visit.test/sites",
        title="入园公告",
        channels=["dom", "ax"],
        elements=[
            Element(
                id=1, role="link", name="详细信息", context="青苔园 正常开放 详细信息", href=LINK
            ),
            Element(
                id=2,
                role="link",
                name="详细信息",
                context="茶梅园 正常开放 详细信息",
                href=LINK + "1",
            ),
        ],
        unnumbered=[UnnumberedLabel(name="详细信息", row="芳草园 临时闭园 详细信息")],
    )


def detail(field="开园时间", value="09:40"):
    return Observation(
        url=LINK,
        title="入园公告",
        channels=["dom", "ax"],
        text=f"入园公告\n青苔园\n{field} {value}\n返回",
        ax=f"heading: 入园公告\nheading: 青苔园\n{field}\ntime: {value}\n[1] link 返回",
        elements=[Element(id=1, role="link", name="返回")],
    )


def remember(goal=GOAL, **kwargs):
    m = TraceMemory(goal=goal)
    m.remember(
        listing(),
        Decision(action=CLICK, intent="查看时间"),
        Outcome(detail="测试", **{"ok": True, "changed": True, **kwargs}),
    )
    return m


def test_answer_hint_only_lives_for_the_direct_transition_and_never_submits():
    memory = remember()
    assert memory.time_query
    current = detail()
    hint = constraints(GOAL, current, memory)
    assert "09:40" in hint and "青苔园" in hint and "finish" in hint
    assert "09:40" not in constraints("别的目标", current, memory)
    memory.remember(
        current,
        Decision(action=Action(tool="wait"), intent="等待"),
        Outcome(ok=True, detail="无变化", changed=False),
    )
    assert memory.time_query is None and "09:40" not in constraints(GOAL, current, memory)
    for transition in ({"ok": False}, {"changed": False}, {"changed": None}, {"relocated": True}):
        assert remember(**transition).time_query is None


def test_matching_status_at_either_end_takes_priority_over_a_regular_schedule():
    goal = "请问青苔园几点开门？如果内部维修就直接回答“内部维修”。"
    current = detail()
    query = followed_time_link(goal, listing(), CLICK)
    assert query and query.reminder(current)
    current.text += "\n内部维修"
    assert not query.reminder(current)
    previous = listing()
    previous.elements[0].context = "青苔园 内部维修 详细信息"
    assert followed_time_link(goal, previous, CLICK) is None
    assert not followed_time_link(goal + "并附地点。", listing(), CLICK)


@pytest.mark.parametrize(
    "field,value",
    [
        ("闭园时间", "09:40"),
        ("开园时间", "15:00"),
        ("开园时间", "25:39"),
        ("开始受理", "09:40"),
        ("预计开园时间", "09:40"),
        ("开园时间", "9点"),
        ("昨日开园时间", "09:40"),
        ("售票处开园时间", "09:40"),
        ("非开园时间", "09:40"),
        ("开园时间", "09:4５"),
        ("原定开园时间", "09:40"),
        ("开园时间", "09:40:13"),
        ("开园时间", "09:40–10:40"),
        ("开园时间", "09:40 出发"),
    ],
)
def test_no_field_guessing_or_time_conversion(field, value):
    assert not remember().time_query.reminder(detail(field, value))


@pytest.mark.parametrize(
    "kind",
    [
        "ax-missing",
        "wrong-heading",
        "ax-time",
        "ax-label",
        "old-title",
        "form",
        "dialog",
        "changed",
        "clipped",
        "other-site",
        "two-times",
        "vision",
        "many-tabs",
        "dom-only",
    ],
)
def test_untrusted_or_incomplete_detail_evidence(kind):
    o = detail()
    if kind == "ax-missing":
        o.ax = ""
    if kind == "wrong-heading":
        o.ax = o.ax.replace("青苔园", "芳草园")
    if kind == "ax-time":
        o.ax = o.ax.replace("09:40", "09:41")
    if kind == "ax-label":
        o.ax = o.ax.replace("开园时间", "非开园时间")
    if kind == "old-title":
        o.title = "上周安排"
    if kind == "form":
        o.elements.append(Element(id=2, role="textbox"))
    if kind == "dialog":
        o.modal = True
    if kind == "changed":
        o.text = o.text.replace("青苔园", "茶梅园")
    if kind == "clipped":
        o.truncated = True
    if kind == "other-site":
        o.url = LINK + "1"
    if kind == "two-times":
        o.text += "\n上周开园时间 08:00"
    if kind == "vision":
        o.channels = ["vision"]
    if kind == "dom-only":
        o.channels = ["dom"]
    if kind == "many-tabs":
        from webpilot.models import Tab

        o.tabs = [Tab(id=i, title="入园公告", current=i == 1) for i in (1, 2)]
    assert not remember().time_query.reminder(o)


@pytest.mark.parametrize(
    "question",
    [
        "青苔园的开门和关门时间。",
        "青苔园的开门时间，然后填写表单。",
        "青苔园的开门时间并预约。",
        "青苔园的开门时间及费用。",
        "青苔园的开门时间。只回答地点名称。",
        "青苔园的开门时间，连名字一起发我。",
        "青苔园的关门时间。",
        "青苔园的明天开放时间。",
        "青苔园的开门时间，回复格式为中文数字。",
        "青苔园的开门时间，若能开门也给个联系电话。",
        "青苔园的开门时间？若闭园回复地点地址。",
        "青苔园今晚几点开门？",
    ],
)
def test_remaining_actions_or_more_than_one_fact_do_not_get_a_time_only_instruction(question):
    m = remember("查询" + question)
    assert not m.time_query or not m.time_query.reminder(detail())


def test_wrong_target_or_non_navigation_is_not_an_arrival():
    for action in (
        Action(tool="click", target=2),
        Action(tool="press", target=1, value="Enter"),
        Action(tool="inspect"),
        Action(tool="hover", target=1),
    ):
        assert followed_time_link(GOAL, listing(), action) is None
    for href in ("", listing().url):
        o = listing()
        o.elements[0].href = href
        assert followed_time_link(GOAL, o, CLICK) is None


@pytest.mark.parametrize(
    "question,label",
    [
        ("何时有首趟车", "首班发车时间"),
        ("几时开场", "开场时间"),
        ("几点开始受理", "受理时间"),
        ("什么时候关门", "闭园时间"),
        ("几点入场", "开始入场"),
        ("几时能抵达", "到达时间"),
        ("几点开门", "今日开园时间"),
    ],
)
def test_distinct_meanings_with_a_single_literal_clock(question, label):
    goal = f"请问青苔园{question}？"
    query = followed_time_link(goal, listing(), CLICK)
    assert query and "09：40" in query.reminder(detail(label, "09：40"))


def timetable(*entries):
    current = detail()
    body = "\n".join(f"{field}\n{value}" for field, value in entries)
    ax_body = "\n".join(f"{field}\ntime: {value}" for field, value in entries)
    current.text = f"入园公告\n青苔园\n{body}\n返回"
    current.ax = f"heading: 入园公告\nheading: 青苔园\n{ax_body}\n[1] link 返回"
    return current


@pytest.mark.parametrize(
    "question, labels, expected",
    [
        ("几点开门", ("开门时间", "闭园时间"), "08:35"),
        ("几点闭园", ("开门时间", "闭园时间"), "19:05"),
        ("几点发最后一班车", ("首班发车", "末班发车"), "19:05"),
        ("最早一趟几点走", ("第一趟", "最后一趟"), "08:35"),
        ("几点到站", ("出发时间", "到达时间"), "19:05"),
        ("几点开课", ("开课时间", "下课时间"), "08:35"),
    ],
)
def test_exact_opposite_time_fields_keep_their_own_value_for_any_order(question, labels, expected):
    query = followed_time_link(f"查一下青苔园{question}？", listing(), CLICK)
    assert query
    pair = list(zip(labels, ("08:35", "19:05"), strict=True))
    for order in (pair, pair[::-1]):
        hint = query.reminder(timetable(*order))
        assert expected in hint
        assert ("19:05" if expected == "08:35" else "08:35") not in hint


@pytest.mark.parametrize(
    "second",
    [
        ("开馆时间", "08:25"),
        ("末班时间", "18:25"),
        ("明日闭园时间", "18:25"),
        ("闭园时间", "24:25"),
        ("闭园时间", "09:40"),
        ("闭园时间", "9：40"),
        ("情况待定", "09:40"),
    ],
)
def test_skip_ambiguous_or_unrelated_time_pairs(second):
    query = remember().time_query
    assert not query.reminder(timetable(("开园时间", "09:40"), second))


def test_label_and_value_must_be_adjacent_in_both_readings():
    query = remember().time_query
    o = timetable(("开园时间", "09:40"))
    assert "09:40" in query.reminder(o)
    o.ax = o.ax.replace("time: ", "备注\n")
    assert not query.reminder(o)
    o = timetable(("开园时间", "09:40"), ("闭园时间", "18:00"))
    o.ax = o.ax.replace("开园", "临时").replace("闭园", "开园").replace("临时", "闭园")
    assert not query.reminder(o)
    o = timetable(("开园时间", "09:40"))
    o.text = o.text.replace("09:40", "请返回\n09:40")
    assert not query.reminder(o)


@pytest.mark.parametrize(
    "request_suffix", ["并预约座位", "，也说一下地点", "，顺便告诉我闭园时间", "，若开门就买票"]
)
def test_time_question_cannot_hide_a_second_action(request_suffix):
    q = followed_time_link(f"查询青苔园几点开门{request_suffix}。", listing(), CLICK)
    assert q is None
