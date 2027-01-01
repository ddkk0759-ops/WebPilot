"""Counterfactual lookups in small tables with repeated, independently necessary keys."""

from __future__ import annotations

import json
from dataclasses import dataclass
from html import escape

from grid_cases import PAGE, Question, Sheet, Split, Start, digest

from webpilot.models import Budget, FieldQuery, Policy, RowCondition, RunRequest

Axis = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class Topic(Sheet):
    other: tuple[Axis, Axis, Axis]


TOPICS: dict[Split, tuple[Topic, ...]] = {
    "development": (
        Topic(
            "接驳时刻表",
            "站点",
            ("西门", "西门口", "东门", "北门"),
            ("首班车", "末班车", "加班车", "直达车"),
            "time",
            (
                ("方向", ("去程", "返程", "内环", "外环")),
                ("日期", ("周六", "周日")),
                ("线路", ("青线", "红线")),
            ),
        ),
        Topic(
            "设备寄存处",
            "楼名",
            ("杏园", "杏园南楼", "竹园", "桂园"),
            ("相机柜", "电池柜", "镜头柜", "支架柜"),
            "code",
            (
                ("楼层", ("一层", "二层", "三层", "四层")),
                ("组别", ("甲组", "乙组")),
                ("时段", ("上午", "下午")),
            ),
        ),
        Topic(
            "分区配送余量",
            "发货区",
            ("东区", "西区", "南区", "北区"),
            ("大件限额", "小件限额", "常温限额", "冷藏限额"),
            "count",
            (
                ("收货区", ("西区", "东区", "新区", "老区")),
                ("车型", ("货车", "厢车")),
                ("班次", ("早班", "晚班")),
            ),
        ),
        Topic(
            "校园活动分区",
            "场馆",
            ("体育馆", "体育馆北厅", "科技馆", "图书馆"),
            ("签到区", "集合区", "休息区", "展示区"),
            "place",
            (
                ("活动", ("绘画", "合唱", "朗读", "书法")),
                ("场次", ("首场", "末场")),
                ("组别", ("少儿组", "青年组")),
            ),
        ),
    ),
    "holdout": (
        Topic(
            "修理工位安排",
            "车间",
            ("工坊 A", "工坊 AB", "工坊 C", "工坊 D"),
            ("装配台", "检修台", "测试台", "清洁台"),
            "code",
            (
                ("工种", ("木工", "钳工", "焊工", "车工")),
                ("星期", ("周三", "周四")),
                ("值班组", ("白班", "夜班")),
            ),
        ),
        Topic(
            "图书领取清单",
            "所属馆",
            ("南馆", "北馆", "东馆", "西馆"),
            ("期刊册数", "图书册数", "报刊册数", "画册册数"),
            "count",
            (
                ("领取馆", ("北馆", "南馆", "新馆", "主馆")),
                ("季度", ("春季", "夏季")),
                ("语种", ("中文", "英文")),
            ),
        ),
        Topic(
            "乐团排练日程",
            "曲目",
            ("星河", "星河之夜", "溪流", "春风"),
            ("入场时间", "开场时间", "合练时间", "离场时间"),
            "time",
            (
                ("乐团", ("弦乐团", "管乐团", "民乐团", "合唱团")),
                ("日期", ("周一", "周五")),
                ("场次", ("首场", "次场")),
            ),
        ),
        Topic(
            "市集摊位导览",
            "街区",
            ("石桥", "石桥街", "柳岸", "竹林"),
            ("服务点", "饮水点", "寄存点", "问询点"),
            "place",
            (
                ("类别", ("陶艺", "花艺", "果蔬", "茶饮")),
                ("批次", ("第一批", "第二批")),
                ("展位", ("甲区", "乙区")),
            ),
        ),
    ),
}


@dataclass(frozen=True)
class Lookup(Question):
    """Four lookups per page. Change one filter, the output column, or both."""

    @property
    def name(self) -> str:
        return "multikey-" + super().name

    @property
    def subject(self) -> Topic:
        return TOPICS[self.split][self.sheet]

    @property
    def axes(self) -> tuple[Axis, ...]:
        topic = self.subject
        axes = ((topic.identity, topic.names), *topic.other[: self.variant + 1])
        shift = (self.sheet + self.variant + int(self.split == "holdout")) % len(axes)
        return axes[shift:] + axes[:shift]

    def keys(self, row: int) -> dict[str, str]:
        # Rows 0 and 1 differ on axis 0. For each of them at least one
        # competitor remains if *any* axis is left out.
        other = row // 2
        rest = {
            2: (other,),
            3: (other & 1, other >> 1),
            4: tuple(int(other == i) for i in (1, 2, 3)),
        }[len(self.axes)]
        positions = (row & 1, *rest)
        offset = self.sheet + self.variant + int(self.split == "holdout")
        return {
            label: choices[index ^ ((offset + i) % 2)]
            for i, ((label, choices), index) in enumerate(zip(self.axes, positions, strict=True))
        }

    @property
    def row(self) -> int:
        return self.side % 2

    @property
    def column(self) -> int:
        return (self.sheet + self.variant + self.side // 2 + int(self.split == "holdout")) % 4

    def value(self, row: int, col: int) -> str:
        n = (
            13 * (4 * row + col) + self.sheet * 7 + self.variant + 5 * (self.split == "holdout")
        ) % 32
        match self.subject.kind:
            case "code":
                return f"{'RPTC'[n % 4]}-{147 + n:03d}"
            case "time":
                hours = (6, 18, 20, 13) if self.split == "development" else (13, 14, 15, 17)
                minute = 5 * ((row * 5 + self.variant + col * 3) % 12)
                return f"{hours[col]:02d}:{minute:02d}"
            case "place":
                return f"{n // 8 + 1} 层 {'ABCDEFGH'[n % 8]} 区"
            case "count":
                return str(113 + 7 * n)

    @property
    def goal(self) -> str:
        keys = list(self.keys(self.row).items())
        target = self.subject.labels[self.column]
        if self.split == "development":
            if self.variant == 0:
                phrase = "、".join(f"{key}为{val}" for key, val in keys)
                return f"请查{phrase}的{target}，只抄写表格原文。"
            if self.variant == 1:
                phrase = "，".join(f"{key}={val}" for key, val in reversed(keys))
                return f"查一下{target}。条件是{phrase}。只回答单元格内容。"
            phrase = "、".join(f"{key}「{val}」" for key, val in keys)
            return f"{phrase}对应的{target}是什么？只给原文。"
        if self.variant == 0:
            phrase = "，".join(f"{key}是{val}" for key, val in reversed(keys))
            return f"{phrase}。这条记录的{target}是多少？只返回原文。"
        if self.variant == 1:
            phrase = " / ".join(f"{key}：{val}" for key, val in keys)
            return f"只抄{target}这一格。{phrase}。"
        phrase = "，".join(f"{key}为“{val}”" for key, val in reversed(keys))
        return f"只要表中的{target}。{phrase}。"

    def request(self, start: Start) -> RunRequest:
        if start != "live":
            raise ValueError("多条件对照只从空历史开始")
        return RunRequest(
            policy=Policy.MODEL,
            start_url=PAGE,
            goal=self.goal,
            record=False,
            budget=Budget(steps=3, replans=2, seconds=180),
            verify_field=FieldQuery(
                name=self.subject.labels[self.column],
                where=tuple(
                    RowCondition(column=k, value=v) for k, v in self.keys(self.row).items()
                ),
            ),
        )

    @property
    def order(self) -> tuple[int, ...]:
        bias = (self.sheet * 3 + self.variant * 2 + int(self.split == "holdout")) % 8
        return tuple((i + bias) % 8 for i in (4, 2, 7, 1, 6, 0, 5, 3))

    @property
    def headers(self) -> list[str]:
        labels = list(self.subject.labels)
        keys = list(self.keys(0))
        if self.split == "holdout":
            labels.reverse()
            keys.reverse()
        if self.variant == 1:
            return [*labels[:2], *keys, *labels[2:]]
        if self.variant == 2:
            return [x for pair in zip(keys, labels, strict=True) for x in pair]
        return [*keys, *labels]

    def render(self) -> str:
        title = escape(self.subject.title)
        labels = self.headers
        heading = "".join(f"<th scope=col>{escape(h)}</th>" for h in labels)
        rows = []
        for i in self.order:
            cells = self.keys(i)
            cells.update({label: self.value(i, j) for j, label in enumerate(self.subject.labels)})
            row = "".join(f"<td>{escape(cells[h])}</td>" for h in labels)
            rows.append(f"<tr>{row}</tr>")
        return f"""<!doctype html><html lang=zh-CN><meta charset=utf-8><title>{title}</title>
<style>body{{font:16px sans-serif;margin:30px}}table{{border-collapse:collapse;width:100%}}
th,td{{padding:8px;border:1px solid #a3abbd;text-align:left;white-space:nowrap}}
th{{background:#e5edfb}}</style><h1>{title}</h1><table><thead><tr>{heading}</tr></thead>
<tbody>{"".join(rows)}</tbody></table></html>"""


def lookups(split: Split) -> list[Lookup]:
    return [Lookup(split, s, v, i) for s in range(4) for v in range(3) for i in (0, 3, 1, 2)]


def signature(split: Split) -> str:
    records = [
        (q.name, q.request("live").model_dump_json(), q.render(), q.answer, q.neighbor)
        for q in lookups(split)
    ]
    return digest(json.dumps(records, ensure_ascii=False, separators=(",", ":")))
