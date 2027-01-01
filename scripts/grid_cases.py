"""Synthetic grids for a held-out, row-swapped evaluation of natural answers and retries."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from html import escape
from typing import Literal

from webpilot.models import Budget, FieldQuery, Policy, RowCondition, RunRequest

Split = Literal["development", "holdout"]
Start = Literal["live", "neighbor"]
ORIGIN = "https://records.example"
PAGE = ORIGIN + "/notice"


@dataclass(frozen=True)
class Sheet:
    title: str
    identity: str
    names: tuple[str, ...]
    labels: tuple[str, ...]
    kind: Literal["code", "time", "place", "count"]


DEVELOPMENT = (
    Sheet(
        "阅览室寄存柜分配",
        "阅览室",
        ("陶瓷馆", "陶艺馆", "丝绸馆", "丝路馆", "园林馆", "园艺馆"),
        ("雨伞柜", "背包柜", "头盔柜", "水杯柜", "器材柜", "图纸柜"),
        "code",
    ),
    Sheet(
        "节日班车发车时刻",
        "站名",
        ("长桥东", "长桥西", "云谷北", "云谷南", "花坞北", "花坞南"),
        ("周五首班", "周五末班", "周六首班", "周六末班", "周日首班", "周日末班"),
        "time",
    ),
    Sheet(
        "创作营空间安排",
        "小组",
        ("红陶组", "白陶组", "制版组", "印版组", "竹编组", "藤编组"),
        ("签到地点", "领料地点", "示范地点", "实操地点", "讲评地点", "归还地点"),
        "place",
    ),
    Sheet(
        "社区图书漂流清点",
        "驿站",
        ("清泉站", "青泉站", "海棠站", "海桐站", "西桥站", "西乔站"),
        ("散文册数", "小说册数", "传记册数", "画册数量", "诗集册数", "童书册数"),
        "count",
    ),
)
HOLDOUT = (
    Sheet(
        "春季社团教室借用单",
        "社团",
        ("弦乐社", "管乐社", "象棋社", "围棋社", "科幻社", "科普社"),
        ("第一周", "第二周", "第三周", "第四周", "第五周", "第六周"),
        "place",
    ),
    Sheet(
        "巡展作品清单",
        "作品",
        ("秋山", "秋水", "冬日", "冬夜", "早春", "晚春"),
        ("原稿编号", "线稿编号", "色稿编号", "展牌编号", "包装编号", "副本编号"),
        "code",
    ),
    Sheet(
        "温室自动灌溉安排",
        "温室",
        ("东区一号", "东区二号", "南区一号", "南区二号", "西区一号", "西区二号"),
        ("晴天早间", "晴天晚间", "阴天早间", "阴天晚间", "多云早间", "多云晚间"),
        "time",
    ),
    Sheet(
        "观测记录统计",
        "样地",
        ("松岭上段", "松岭下段", "溪湾上段", "溪湾下段", "白沙上段", "白沙下段"),
        ("四月上旬", "四月下旬", "五月上旬", "五月下旬", "六月上旬", "六月下旬"),
        "count",
    ),
)
FORMS = {
    "development": (
        "查一下{entity}的{label}，只回答表格里的原文。",
        "帮我看{entity}，把{label}这一项原样发给我，不要加说明。",
        "请查“{entity}”这一行，直接返回“{label}”列的值。",
    ),
    "holdout": (
        "表上写的{label}是什么？我要的是{entity}，只给出格内内容。",
        "只抄录{entity}对应的{label}，大小写、单位和标点照原样。",
        "看下{entity}这项。我只想知道{label}，回复单元格原文即可。",
    ),
}


def digest(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class Question:
    split: Split
    sheet: int
    variant: int
    side: int

    @property
    def name(self) -> str:
        return f"{self.split}-{self.sheet}-{self.variant}-{self.side}"

    @property
    def subject(self) -> Sheet:
        return (DEVELOPMENT if self.split == "development" else HOLDOUT)[self.sheet]

    @property
    def row(self) -> int:
        return 2 * ((self.sheet + self.variant) % 3) + self.side

    @property
    def column(self) -> int:
        return (self.sheet + self.variant * 2 + (self.split == "holdout")) % 6

    def value(self, row: int, col: int) -> str:
        # Coprime multipliers permute 36 cells. Both tasks for one HTML file share every value.
        delta = 9 * self.variant + 5 * self.sheet + (7 if self.split == "holdout" else 0)
        n = (17 * (6 * row + col) + delta) % 36
        match self.subject.kind:
            case "code":
                return f"{'KQRYPT'[n % 6]}-{140 + n:03d}"
            case "place":
                return f"{n // 6 + 1} 层 {'ABCDEF'[n % 6]}区"
            case "time":
                minute = 5 * ((row * 5 + col * 2 + delta) % 12)
                return f"{(6 if col % 2 == 0 else 19) + col // 2:02d}:{minute:02d}"
            case "count":
                return str(102 + 3 * n)

    @property
    def answer(self) -> str:
        return self.value(self.row, self.column)

    @property
    def neighbor(self) -> str:
        return self.value(self.row ^ 1, self.column)

    @property
    def goal(self) -> str:
        template = FORMS[self.split][self.variant]
        return template.format(
            entity=self.subject.names[self.row], label=self.subject.labels[self.column]
        )

    def request(self, start: Start) -> RunRequest:
        extra = int(start == "neighbor")
        return RunRequest(
            policy=Policy.MODEL,
            start_url=PAGE,
            goal=self.goal,
            record=False,
            budget=Budget(steps=3 + extra, replans=2 + extra, seconds=180),
            verify_field=FieldQuery(
                name=self.subject.labels[self.column],
                where=RowCondition(
                    column=self.subject.identity, value=self.subject.names[self.row]
                ),
            ),
        )

    def render(self) -> str:
        s = self.subject
        groups: tuple[tuple[int, ...], ...]
        if self.split == "development":
            order = ((-1, 0, 1, 2, 3, 4, 5), (5, 2, -1, 4, 1, 3, 0), (0, 2, 4, 5, 3, 1, -1))[
                self.variant
            ]
            groups = (((0, 1, 2, 3, 4, 5),), ((4, 5, 0, 1, 2, 3),), ((2, 4, 0), (3, 5, 1)))[
                self.variant
            ]
            heading = "公共资料台"
        else:
            order = ((4, -1, 2, 0, 3, 1, 5), (1, 3, 5, -1, 0, 2, 4), (3, 1, 0, 4, 5, -1, 2))[
                self.variant
            ]
            groups = (((5, 0, 1), (4, 3, 2)), ((0, 2, 4, 1, 3, 5),), ((5, 4), (3, 2), (1, 0)))[
                self.variant
            ]
            heading = "本期公示"
        labels = "".join(
            '<th scope="col">' + escape(s.identity if i < 0 else s.labels[i]) + "</th>"
            for i in order
        )
        tables = []
        for index, group in enumerate(groups, start=1):
            lines = []
            for row in group:
                fields = []
                for col in order:
                    if col < 0:
                        tag = 'th scope="row"' if self.split == "development" else "td"
                        value = s.names[row]
                    else:
                        tag = "td"
                        value = self.value(row, col)
                    word = escape(value)
                    if self.split == "holdout":
                        word = f"<span>{word}</span>"
                    fields.append(f"<{tag}>{word}</{tag.split()[0]}>")
                lines.append("<tr>" + "".join(fields) + "</tr>")
            caption = f"<caption>第 {index} 组</caption>" if len(groups) > 1 else ""
            tables.append(
                f"<table>{caption}<thead><tr>{labels}</tr></thead><tbody>{''.join(lines)}</tbody></table>"
            )
        return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{escape(s.title)}</title>
<style>body{{margin:20px 36px;background:#f7f9ff;color:#14294b;font:16px/1.4 sans-serif}}
h1{{margin:8px 0 16px;font-size:24px}}table{{border-collapse:collapse;background:white;width:100%;margin:0 0 10px}}
td,th{{text-align:center;padding:7px;border:1px solid #d0ddf1}}thead th{{background:#e4edfd}}
caption{{text-align:left;font-size:14px;padding-bottom:4px}}p{{margin:8px 0;color:#4e6185;font-size:14px}}
tr:nth-child(even){{background:#f5f8ff}}</style>
<main><p>{heading}</p><h1>{escape(s.title)}</h1>{"".join(tables)}
<p>本页用于演示，数据均为虚构。</p></main></html>"""


def questions(split: Split) -> list[Question]:
    return [Question(split, i, v, side) for side in (0, 1) for v in range(3) for i in range(4)]


def schedule(split: Split) -> list[tuple[Question, Start]]:
    starts: tuple[Start, Start] = ("live", "neighbor")
    return [
        (q, s)
        for n, q in enumerate(questions(split))
        for s in (starts if n % 2 == 0 else starts[::-1])
    ]


def manifest(split: Split) -> str:
    return digest(
        json.dumps(
            [
                (
                    q.name,
                    start,
                    digest(q.render()),
                    q.request(start).model_dump(),
                    q.answer,
                    q.neighbor,
                )
                for q, start in schedule(split)
            ],
            sort_keys=True,
        )
    )
