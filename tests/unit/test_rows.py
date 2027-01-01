"""Never move an action between visually similar rows without a literal target."""

import pytest

from webpilot.agent.forms import submission_issue
from webpilot.agent.rows import match_row
from webpilot.models import Action, Element, Observation, UnnumberedLabel


def page(rows=("南门", "西门"), text="北门", status="临时关闭"):
    return Observation(
        title="周末市集",
        url="https://market.test/",
        channels=["dom", "ax"],
        elements=[
            Element(id=i, role="button", name="查看摊位", context=f"园区 {name} 开放中 查看摊位")
            for i, name in enumerate(rows, 1)
        ]
        + [Element(id=3, role="link", name="帮助")],
        unnumbered=[UnnumberedLabel(name="查看摊位", row=f"园区 {text} {status} 查看摊位")],
    )


GOAL = "查看北门的摊位。如果页面明确显示该区域临时关闭，只回答“临时关闭”。"


def test_exact_row_ownership_and_only_visible_exception_are_used():
    obs = page()
    match = match_row(GOAL, obs)
    assert match and match.phrase == "北门" and match.target is None and match.others == (1, 2)
    assert match.exception == "临时关闭" and "finish" in match.reminder()
    assert "请核实用户条件" in match.reminder()
    assert "target 为 null，value 为“临时关闭”" in match.reminder()
    assert "stop" not in match.reminder()
    for i in (1, 2):
        assert submission_issue(GOAL, obs, Action(tool="click", target=i))
        assert submission_issue(GOAL, obs, Action(tool="press", target=i, value="Enter"))
        assert submission_issue(GOAL, obs, Action(tool="press", target=i, value="Space"))
        assert not submission_issue(GOAL, obs, Action(tool="press", target=i, value="Tab"))
        assert not submission_issue(GOAL, obs, Action(tool="hover", target=i))
    assert not submission_issue(GOAL, obs, Action(tool="click", target=3))
    assert not submission_issue(GOAL, obs, Action(tool="press", value="Enter"))
    assert not submission_issue(GOAL, obs, Action(tool="finish", value="临时关闭"))
    south = GOAL.replace("北门", "南门")
    match = match_row(south, obs)
    assert match and match.target == 1 and match.others == (2,) and not match.exception
    assert not submission_issue(south, obs, Action(tool="click", target=1))
    assert submission_issue(south, obs, Action(tool="click", target=2))


@pytest.mark.parametrize(
    "status",
    [
        "历史 临时关闭",
        "临时关闭 已恢复",
        "并非 临时关闭",
        "若 临时关闭",
        "临时关闭 临时关闭",
        "临时关闭 已失效",
        "临时关闭 现已开放",
        "已取消：临时关闭",
        "计划 临时关闭",
    ],
)
def test_old_or_uncertain_status_is_not_a_basis_for_answering(status):
    obs = page(status=status)
    match = match_row(GOAL, obs)
    assert match and not match.exception and "finish" not in match.reminder()
    assert submission_issue(GOAL, obs, Action(tool="click", target=1))


@pytest.mark.parametrize(
    "condition",
    [
        "若北门不是临时关闭，只回答“临时关闭”。",
        "若北门并非临时关闭，只回答“临时关闭”。",
        "若北门临时关闭后已恢复，只回答“临时关闭”。",
        "若其他区域临时关闭，只回答“临时关闭”。",
        "若停车场临时关闭，只回答“临时关闭”。",
        "若北门临时关闭，只回答“暂停服务”。",
        "若北门临时关闭，只回答“临时关闭”。然后继续。",
        "若北门临时关闭，只回答状态。",
        "",
    ],
)
def test_not_enough_evidence_to_suggest_finishing(condition):
    match = match_row("查看北门的摊位。" + condition, page())
    assert match and not match.exception and "finish" not in match.reminder()
    match = match_row(GOAL, page(status="并未临时关闭"))
    assert match and not match.exception and "不能判断" in match.reminder()


@pytest.mark.parametrize(
    "task",
    [
        "比较北门和南门的摊位。",
        "依次点击北门和西门。",
        "不要查看北门。",
        "查看北门的摊位。再看南门的。",
        "查看大北门的摊位。",
        "查看北门广场。",
        "查看临时关闭的摊位。",
        "打开摊位。",
        "选择北门，若南门有空先去南门。",
        "查看北门，查看西门。",
        "选择北门或西门。",
        "查看北门的摊位。如果关闭，可以选其他开放入口。",
        "查看北门的摊位。若没有该入口，改为点另一行。",
    ],
)
def test_ambiguous_goals_with_no_unique_identity_are_left_to_planner(task):
    assert not match_row(task, page())


@pytest.mark.parametrize(
    "attr,value",
    [
        ("channels", ["vision"]),
        ("channels", ["ax"]),
        ("modal", True),
        ("truncated", True),
        ("unnumbered", []),
        ("elements", []),
    ],
)
def test_incomplete_or_non_dom_views_cannot_veto(attr, value):
    obs = page()
    setattr(obs, attr, value)
    assert not match_row(GOAL, obs)


def test_same_or_partial_identity_and_later_changes_do_not_inherit_a_previous_decision():
    assert not match_row(GOAL, page(("北门", "南门")))
    assert not match_row(GOAL, page(("北门广场", "南门")))
    for attr, value in (
        ("disabled", True),
        ("visible", False),
        ("sensitive", True),
        ("context", ""),
    ):
        obs = page()
        setattr(obs.elements[0], attr, value)
        assert not match_row(GOAL, obs)
    obs = page()
    assert match_row(GOAL, obs)
    obs.unnumbered = []
    assert not submission_issue(GOAL, obs, Action(tool="click", target=1))


def test_ascii_identity_uses_complete_words_and_preserves_case():
    obs = page(("Seoul", "Paris"), "York")
    assert match_row("Open York.", obs)
    for name in ("Yorkshire", "york", "New-York"):
        assert not match_row(f"Open {name}.", obs)
    assert not match_row("Compare Paris and York.", obs)


def test_explicit_attribution_survives_different_leading_fields_and_output_instructions():
    obs = page(("短篇 文集 江弦 著", "文集 何远 著"), "缺席 · 青少年组 文集 宋馨 著", "")
    goal = "在活动列表中选出宋馨写的《文集》，打开对应的摊位。最后只回答摊位编号。如果页面明确说明目标作者缺席，只回答“缺席”。"
    row = match_row(goal, obs)
    assert row and row.phrase == "宋馨" and row.target is None and row.exception == "缺席"
    assert match_row(goal.replace("宋馨", "江弦"), obs).target == 1
    assert not match_row(goal.replace("宋馨", "缺席"), obs)
    assert not match_row(goal.replace("回答摊位编号", "回答江弦的摊位编号"), obs)
    obs.elements[0].context = "合著 文集 江弦 著 何远 著"
    assert not match_row(goal, obs)
    obs.elements[0].context = "文集 江弦"
    assert not match_row(goal, obs)


@pytest.mark.parametrize(
    "goal",
    [
        "我想知道北门几点能进，碰上临时关闭就直接回复“临时关闭”。",
        "请帮我看看北门几点开门，要是临时关闭，就回「临时关闭」。",
        "帮忙查一下北门什么时候能进。遇到临时关闭请直接回答：临时关闭。",
        "请问北门几点开？如果页面显示北门临时关闭，只返回“临时关闭”。",
        '麻烦查下北门的摊位, 若临时关闭的话就只答"临时关闭"。',
        "想问一下北门何时能进，万一临时关闭，告诉我“临时关闭”就好。",
        "能帮我看下北门几时开吗？如遇临时关闭，直接回我‘临时关闭’。",
    ],
)
def test_single_target_spoken_requests_share_the_same_condition_with_a_literal_answer(goal):
    obs = page()
    closed = match_row(goal, obs)
    assert closed and closed.exception == "临时关闭" and closed.phrase == "北门"
    assert "finish" in closed.reminder()
    for el in obs.elements[:2]:
        assert submission_issue(goal, obs, Action(tool="click", target=el.id))
    opened = match_row(goal.replace("北门", "西门"), obs)
    assert opened and opened.target == 2 and not opened.exception and opened.others == (1,)


@pytest.mark.parametrize(
    "condition",
    [
        "碰上临时关闭就直接回复“已关闭”。",
        "碰上临时关闭就直接回复“临时关闭”。并且再去服务台登记。",
        "如果停车场临时关闭，就回“临时关闭”。",
        "如果大北门临时关闭，只回答“临时关闭”。",
        "要是之前临时关闭，就回答“临时关闭”。",
        "如果该区域曾经临时关闭，只回答“临时关闭”。",
        "若页面没有明确显示临时关闭，请回复“临时关闭”。",
        "碰上并非临时关闭就直接回复“临时关闭”。",
        "如果临时关闭或正在维修，只回答“临时关闭”。",
        "如果临时关闭，就直接回复“临时关闭」。",
        "若临时关闭请直接回复。",
        "若临时关闭只回答“临时关闭”并登记。",
        "碰上临时关闭，先发消息再回答“临时关闭”。",
    ],
)
def test_other_subjects_past_tense_and_malformed_quotes_never_supply_a_literal_answer(condition):
    match = match_row("我想知道北门几点能进，" + condition, page())
    assert not match or (not match.exception and "finish" not in match.reminder())


@pytest.mark.parametrize(
    "goal",
    [
        "我想知道大北门几点能进，碰上临时关闭就直接回复“临时关闭”。",
        "我想知道北门广场什么时候开放，要是临时关闭就回“临时关闭”。",
        "我想知道北门和南门几点开，要是临时关闭就回“临时关闭”。",
        "我想知道北门几点开，要是临时关闭就换一家。",
        "请问北门几点开？碰上临时关闭就看另一个入口。",
        "先查一下北门几点开，若临时关闭就再查附近的。",
        "别查北门的摊位，若临时关闭只回答“临时关闭”。",
    ],
)
def test_partial_names_and_spoken_fallbacks_do_not_block_a_different_row(goal):
    assert not match_row(goal, page())


def test_status_must_be_an_independent_field_and_not_the_identity_or_a_control_label():
    for goal in (
        "查看北门的摊位，碰上北门就直接回复“北门”。",
        "查看北门的摊位，要是查看摊位就回“查看摊位”。",
        "查看北门的摊位，如果显示临时关闭就回“临时关闭”。",
    ):
        row = match_row(goal, page(status="临时关闭说明"))
        assert row and not row.exception


@pytest.mark.parametrize(
    "item,when",
    [("花溪驿站", "早上"), ("碧湾服务台", "下午"), ("红松游船", "中午")],
)
def test_short_reference_must_belong_to_the_named_place(item, when):
    obs = page(("绿谷大厅", "林湾大厅"), item)
    lead = f"想打听下{item}{when}几点营业，如果页面显示该"
    tail = "临时关闭，只回答“临时关闭”。"
    match = match_row(lead + item[-2:] + tail, obs)
    assert match and match.exception == "临时关闭"
    for other in ("停车场", "办公楼", "闸机", "处曾经", "地区并非"):
        match = match_row(lead + other + tail, obs)
        assert match and not match.exception


def numbered_directory():
    names = ["荷花池", "小松园", "白云台"]
    rows = [f"{name} 正常开放 开放详情" for name in names]
    return Observation(
        title="公园名录",
        url="https://parks.test/",
        text="公园名录\n" + "\n".join(rows),
        ax="heading: 公园名录\n"
        + "\n".join(
            f"{name}\n正常开放\n[{i}] link 开放详情\n{rows[i - 1]}"
            for i, name in enumerate(names, 1)
        ),
        channels=["dom", "ax"],
        elements=[
            Element(
                id=i,
                role="link",
                name="开放详情",
                text="开放详情",
                context=row,
                href=f"https://parks.test/places/{i}",
            )
            for i, row in enumerate(rows, 1)
        ],
    )


def test_complete_link_directory_needs_no_noninteractive_sibling():
    goal = "请问小松园几点开门？"
    obs = numbered_directory()
    r = match_row(goal, obs)
    assert r and r.target == 2 and r.others == (1, 3)
    assert not submission_issue(goal, obs, Action(tool="click", target=2))
    assert submission_issue(goal, obs, Action(tool="click", target=1))
    assert not match_row("小松园和白云台的开门时间", obs)
    assert not match_row("别查小松园，打开第二个公园", obs)


@pytest.mark.parametrize(
    "problem",
    [
        "fragment",
        "other-host",
        "no-text",
        "no-ax",
        "stale-label",
        "incomplete",
        "hover",
        "covered",
        "renamed",
        "clipped",
        "sensitive",
        "button",
        "popup",
        "same-address",
        "hidden",
        "dialog",
        "many-labels",
    ],
)
def test_gap_in_a_fully_numbered_directory_never_blocks_a_control(problem):
    o = numbered_directory()
    e = o.elements[0]
    if problem == "fragment":
        e.href = o.url
    if problem == "other-host":
        e.href = o.url.rstrip("/") + ".example/path"
    if problem == "no-text":
        o.text = ""
    if problem == "no-ax":
        o.channels = ["dom"]
    if problem == "stale-label":
        o.ax = o.ax.replace("小松园", "白石园")
    if problem == "incomplete":
        o.text += "\n第四园 开放详情"
    if problem == "hover":
        e.role = "hover"
    if problem == "covered":
        e.center_covered = True
    if problem == "renamed":
        e.text = "展开"
    if problem == "clipped":
        o.truncated = True
    if problem == "sensitive":
        e.sensitive = True
    if problem == "button":
        e.role = "button"
    if problem == "popup":
        e.popup = True
    if problem == "same-address":
        e.href = o.elements[1].href
    if problem == "hidden":
        e.visible = False
    if problem == "dialog":
        o.modal = True
    if problem == "many-labels":
        o.elements.append(Element(id=4, role="button", name="复制"))
    assert not match_row("查询小松园的开门时间。", o)


def test_complete_longer_name_is_distinct_from_a_shorter_same_prefix():
    o = page(("东站", "北站"), "东站北区")
    goal = "请问东站北区今天几点开放？遇到临时关闭就说“临时关闭”。"
    r = match_row(goal, o)
    assert r and r.exception == "临时关闭" and r.phrase == "东站北区"
    assert not match_row(goal.replace("东站北区", "东站"), o)
    assert not match_row(goal.replace("东站北区", "东站北区和东站"), o)


def test_short_name_only_matches_when_both_terms_and_their_states_are_explicit():
    names = ["金松苑南区", "金松苑", "北辰苑"]
    label = "开放详情"
    o = numbered_directory()
    o.elements = o.elements[:2]
    rows = [
        f"{n} {s} {label}" for n, s in zip(names, ("正常开放", "维护中", "正常开放"), strict=True)
    ]
    o.elements[0].context = rows[0]
    o.elements[1].context = rows[2]
    o.unnumbered = [UnnumberedLabel(name=label, row=rows[1])]
    o.text = "\n".join(rows)
    o.ax = (
        "term: 金松苑南区\ndefinition: 正常开放\n[1] link 开放详情\n"
        "term: 金松苑\ndefinition: 维护中\ndefinition: 开放详情\n"
        "term: 北辰苑\ndefinition: 正常开放\n[2] link 开放详情"
    )
    goal = "请问金松苑几点开门？若维护中就答“维护中”。"
    row = match_row(goal, o)
    assert row and not row.target and row.exception == "维护中"
    assert not match_row(goal.replace("若维护中", "若金松苑南区维护中"), o)
    assert match_row(goal.replace("金松苑", "金松苑南区"), o).target == 1
    for before, after in (
        ("term: 金松苑南区", "金松苑南区"),
        ("definition: 维护中", "definition: 已恢复"),
        ("[1] link", "[2] link"),
        ("term: 北辰苑", "term: 金松苑"),
        ("[2] link", "[2] button"),
        ("definition: 开放详情", "definition: 开放说明"),
    ):
        verify = o.model_copy(update={"ax": o.ax.replace(before, after)})
        assert not match_row(goal, verify)
    assert not match_row(goal, o.model_copy(update={"channels": ["dom"]}))
    assert not match_row(goal, o.model_copy(update={"text": o.text.replace("维护中", "已恢复")}))


def emphasised_directory(role="strong"):
    obs = numbered_directory()
    names = [e.context.split()[0] for e in obs.elements]
    for e, name in zip(obs.elements, names, strict=True):
        e.context = name + " " + e.name
    obs.text = "公园名录\n" + "\n".join(f"{name}\n开放详情" for name in names)
    obs.ax = "heading: 公园名录\n" + "\n".join(
        f"{role}: {name}\n[{i}] link 开放详情\n{name} 开放详情" for i, name in enumerate(names, 1)
    )
    return obs


@pytest.mark.parametrize("role", ["strong", "emphasis"])
@pytest.mark.parametrize(
    "phrase",
    [
        "星期天几点开门",
        "周四最早一班是几点",
        "的周五首班时间",
        "周三什么时候开园",
        "周六末班车几点发车",
    ],
)
def test_semantic_emphasis_requires_a_complete_link_list(role, phrase):
    from webpilot.agent.rows import resolved_group

    obs = emphasised_directory(role)
    goal = "查一下小松园" + phrase + "，只回答 HH:MM。"
    row = match_row(goal, obs)
    assert row and row.target == 2 and row.others == (1, 3)
    assert resolved_group(goal, obs) == frozenset((1, 2, 3))
    assert not submission_issue(goal, obs, Action(tool="click", target=2))
    assert submission_issue(goal, obs, Action(tool="click", target=1))


@pytest.mark.parametrize(
    "problem",
    [
        "order",
        "role",
        "extra",
        "no_name",
        "mixed",
        "id",
        "other_text",
        "hidden",
        "overlay",
        "button",
        "disabled",
        "collision",
        "line",
        "row",
    ],
)
def test_missing_or_conflicting_emphasis_does_not_suppress_a_screenshot(problem):
    from webpilot.agent.rows import resolved_group

    obs = emphasised_directory()
    goal = "查一下小松园周四几点开门"
    if problem == "order":
        obs.text = (
            obs.text.replace("荷花池", "朋友").replace("小松园", "荷花池").replace("朋友", "小松园")
        )
    elif problem == "role":
        obs.ax = obs.ax.replace("strong: ", "补充说明: ")
    elif problem == "extra":
        obs.ax += "\nstrong: 新园"
    elif problem == "no_name":
        obs.ax = obs.ax.replace("strong: 荷花池\n", "")
    elif problem == "mixed":
        obs.ax = obs.ax.replace("strong: 小松园", "小松园")
    elif problem == "id":
        obs.ax = obs.ax.replace("[3] link", "[2] link")
    elif problem == "other_text":
        obs.text += "\n另一个时刻表"
    elif problem == "hidden":
        obs.elements[0].visible = False
    elif problem == "overlay":
        obs.elements[0].center_covered = True
    elif problem == "button":
        obs.elements[0].role = "button"
    elif problem == "disabled":
        obs.elements[0].disabled = True
    elif problem == "collision":
        obs.elements[2].href = obs.elements[0].href
    elif problem == "line":
        obs.ax = obs.ax.replace("strong: 白云台", "strong: 小松园")
    else:
        obs.ax = obs.ax.replace("小松园 开放详情", "白云台 开放详情")
    assert not match_row(goal, obs)
    assert not resolved_group(goal, obs)
    assert not submission_issue(goal, obs, Action(tool="click", target=1))


@pytest.mark.parametrize(
    "goal",
    [
        "小松园周日馆几点开门",
        "小松园星期三号线几点开",
        "请问小松园周日或荷花池周六几点开园",
        "别查小松园周五几点开园",
        "小松园周末班车几点发车",
    ],
)
def test_partial_name_or_alternative_does_not_supply_a_weekday_boundary(goal):
    assert not match_row(goal, emphasised_directory())
