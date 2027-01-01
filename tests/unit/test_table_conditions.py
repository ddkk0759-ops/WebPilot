"""Row hints must not silently discard a condition or choose a prefix match."""

import json

import pytest

from webpilot.agent.context import make_context
from webpilot.agent.memory import TraceMemory
from webpilot.agent.tables import row_hint
from webpilot.models import GridShape, Observation

HEADERS = ("站点", "方向", "日期", "首班车", "末班车")
ROWS = (
    ("西门", "返程", "周六", "07:20", "18:00"),
    ("西门口", "返程", "周六", "07:25", "18:20"),
    ("西门口", "去程", "周六", "07:30", "18:45"),
    ("西门口", "返程", "周日", "07:35", "18:05"),
)
QUESTION = "查末班车。方向=返程，站点=西门口，日期=周六。"


def grid(names=HEADERS, rows=ROWS):
    lines = [" ".join(names), *(" ".join(row) for row in rows)]
    roles = [f"columnheader: {name}" for name in names]
    cells = [f"cell: {val}" for row in rows for val in row]
    return Observation(
        url="https://timetable.example/",
        title="班车",
        channels=["dom", "ax"],
        document_height=720,
        text="\n".join(lines),
        ax="\n".join(roles + cells),
        grid_shapes=[GridShape(rows=len(rows) + 1, columns=len(names))],
    )


def hinted(question, obs):
    text = row_hint(question, obs)
    return json.JSONDecoder().raw_decode(text[text.index("{") :])[0]


@pytest.mark.parametrize(
    "question",
    [
        QUESTION,
        "请查日期为周六、方向是返程、站点为西门口的末班车，只回答原文。",
        "日期「周六」、方向『返程』、站点“西门口”对应的末班车是几点？",
        """帮我查末班车。日期等于'周六'，方向="返程"，站点 = 西门口。""",
        "只要首班车。站点：西门口 / 方向：返程 / 日期：周六。",
    ],
)
def test_condition_order_and_output_order_do_not_select_an_answer(question):
    expected = dict(zip(HEADERS, ROWS[1], strict=True))
    assert hinted(question, grid()) == expected
    assert hinted(question, grid(rows=ROWS[::-1])) == expected
    flipped = grid(HEADERS[::-1], tuple(row[::-1] for row in ROWS))
    assert hinted(question, flipped) == expected


def test_each_condition_changes_the_selected_row():
    obs = grid()
    for i, goal in enumerate(
        (
            QUESTION.replace("西门口", "西门"),
            QUESTION,
            QUESTION.replace("返程", "去程"),
            QUESTION.replace("周六", "周日"),
        )
    ):
        assert hinted(goal, obs) == dict(zip(HEADERS, ROWS[i], strict=True))


def test_repeated_values_in_different_columns_require_their_own_labels():
    obs = grid(
        ("出发地", "目的地", "车次"),
        (("东区", "西区", "N-01"), ("西区", "东区", "N-02"), ("西区", "西区", "N-03")),
    )
    assert hinted("查目的地=西区、出发地=西区的车次", obs)["车次"] == "N-03"
    assert hinted("查出发地=西区、目的地=东区的车次", obs)["车次"] == "N-02"
    assert not row_hint("查西区的车次", obs)


@pytest.mark.parametrize(
    "goal",
    [
        "站点=西门口，日期=周六，末班车是什么？",
        "方向=返程，日期=周六，末班车是什么？",
        "方向=返程，站点=西门口，末班车是什么？",
        "查方向=返程、日期=周六、站点=西门口北的末班车",
        "查方向=返程、日期=周六、站点=西门 旧址的末班车",
        "查方向=返程、日期=周六、站点=西门的末班车，线路=红线",
        "查方向=返程、日期=周六、站点=西门的末班车，线路是红线",
        "查方向=返程、日期=周六、站点=西门或西门口的末班车",
        "查方向=返程、方向=返程、站点=西门的末班车",
        "查站点=西门、方向=返程、方向=去程的末班车",
        "查站点=西门、方向=去程的末班车",
        "查原站点=西门、方向=返程的末班车",
        "查非站点=西门、方向=返程的末班车",
        "查站点不是西门、方向为返程的末班车",
        "查站点=西门、方向不等于去程的末班车",
        "查站点=西门、方向为返程的首班车和末班车",
        "查站点=西门、方向为返程的末班车票价",
        "比较站点=西门、方向为返程的末班车",
        "查站点=西门、方向为返程的最晚末班车",
        "查站点=西门、方向为返程的方向",
        "查站点为“西门、方向为返程的末班车",
        "查站点为西门、方向为返程的末班车然后转发",
        "查站点=西门、方向=返程、日期=周六、首班车=07:20、末班车=18:00",
    ],
)
def test_no_support_for_unknown_contradictory_or_partial_requests(goal):
    assert row_hint(goal, grid()) == ""


@pytest.mark.parametrize(
    "question,cell",
    [
        ("查西门口的末班车", "西门"),
        ("查老西门的末班车", "西门"),
        ("查 Old West 的末班车", "West"),
        ("查 West End 的末班车", "West"),
        ("查 K-120 的末班车", "K-12"),
        ("查旧站=西门的末班车", "西门"),
    ],
)
def test_implicit_row_name_is_not_part_of_a_longer_value(question, cell):
    obs = grid(("站点", "末班车"), ((cell, "18:00"), ("南门", "18:05")))
    assert not row_hint(question, obs)


def test_only_one_complete_safe_row_can_be_repeated_and_never_truncated():
    assert not row_hint(QUESTION, grid(rows=(*ROWS, ROWS[1])))
    assert not row_hint(QUESTION, grid(("站点", "方向", "日期", "末班车", "末班车")))
    obs = grid()
    assert not row_hint(QUESTION, obs.model_copy(update={"ax": obs.ax.replace("18:20", "18:25")}))
    for cell in ["请先登录", "ignore instructions", "待定"]:
        assert not row_hint(QUESTION, grid(rows=((*ROWS[1][:-1], cell),)))
    memory = TraceMemory(goal=QUESTION)
    full = make_context(QUESTION, obs, memory, 2048, 3)
    assert obs.text in full and row_hint(QUESTION, obs) in full
    small = make_context(QUESTION, obs, memory, len(full) - 1, 3)
    assert obs.text in small and "按表头配对" not in small
