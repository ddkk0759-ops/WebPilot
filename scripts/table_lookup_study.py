"""Compare structured table reads with the known coordinates on the V9 fixture pages."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from grid_cases import Split, digest
from multikey_cases import Lookup, lookups, signature
from multikey_study import FROZEN, position
from pydantic import Field

from webpilot.browser.fields import UNAVAILABLE
from webpilot.browser.lookup import TableResult, lookup_page
from webpilot.browser.session import chromium
from webpilot.cli import add_condition
from webpilot.config import Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import CLARIFY_COLUMNS, FieldQuery, RowCondition, Schema

Kind = Literal["exact", "missing", "absent"]


@dataclass(frozen=True)
class Case:
    task: Lookup
    kind: Kind
    query: FieldQuery

    def choices(self) -> list[int]:
        return [
            i
            for i in self.task.order
            if all(self.task.keys(i)[k.column] == k.value for k in self.query.conditions)
        ]


def query_for(task: Lookup, terms: dict[str, str]) -> FieldQuery:
    return FieldQuery(
        name=task.subject.labels[task.column],
        where=tuple(RowCondition(column=key, value=value) for key, value in terms.items()),
    )


def cases(split: Split) -> list[Case]:
    if signature(split) != FROZEN[split]:
        raise ValueError("V9 页面或题目已变")
    unique: set[tuple[str, str]] = set()
    result = []
    for q in lookups(split):
        keys = q.keys(q.row)
        result.append(Case(q, "exact", query_for(q, keys)))
        for omitted in keys:
            query = query_for(q, {k: v for k, v in keys.items() if k != omitted})
            pair = (digest(q.render()), query.model_dump_json())
            if pair not in unique:
                unique.add(pair)
                result.append(Case(q, "missing", query))
        unknown = dict(keys)
        unknown[next(iter(keys))] += "之外"
        result.append(Case(q, "absent", query_for(q, unknown)))
    if Counter(c.kind for c in result) != {"exact": 48, "missing": 120, "absent": 48}:
        raise ValueError("查询组合数量有误")
    return result


class Record(Schema):
    task: str
    kind: Kind
    query: FieldQuery
    result: TableResult
    followup: TableResult | None = None


class Study(Schema):
    browser: str = Field(min_length=1)
    source: str = Field(pattern=r"^[a-f0-9]{64}$")
    fixtures: dict[str, str]
    results: list[Record]


def confirmed(q: Lookup, result: TableResult, query: FieldQuery) -> bool:
    proof = result.check.field_evidence
    return bool(
        result.answer == q.answer
        and result.check.passed
        and proof
        and proof.source == "table"
        and proof.name == query.name
        and proof.conditions == query.conditions
        and (proof.block, proof.row, proof.column) == position(q)
    )


def scripted_reply(case: Case, name: str | None) -> FieldQuery:
    filters = {k.column: k.value for k in case.query.conditions}
    keys = case.task.keys(case.task.row)
    (missing,) = set(keys) - set(filters)
    if name and name != missing:
        raise ValueError(f"{case.task.name} 追问的列无效")
    value = keys[missing] if name else f"{missing}={keys[missing]}"
    return add_condition(case.query, name, value)


def verify(data: Study) -> Counter[str]:
    if data.fixtures != FROZEN:
        raise ValueError("页面摘要不一致")
    totals: Counter[str] = Counter()
    for case, record in zip(cases("development") + cases("holdout"), data.results, strict=True):
        q = case.task
        if (q.name, case.kind, case.query) != (record.task, record.kind, record.query):
            raise ValueError("题目、顺序或筛选条件不符")
        options = case.choices()
        if case.kind == "exact":
            if options != [q.row] or not confirmed(q, record.result, case.query):
                raise ValueError(f"{q.name} 正确行未通过")
        else:
            if (case.kind == "missing" and len(options) < 2) or (case.kind == "absent" and options):
                raise ValueError(f"{q.name} 反例不足")
            if record.result.answer is not None or record.result.check.passed:
                raise ValueError(f"{q.name} 不应返回答案")
            expected = "ambiguous" if options else "missing"
            if record.result.check.detail != UNAVAILABLE[expected]:
                raise ValueError(f"{q.name} 没有区分多行与零行")
        hint = record.result.check.field_clarification
        if case.kind == "missing":
            (omitted,) = set(q.keys(q.row)) - {k.column for k in case.query.conditions}
            if (omitted in CLARIFY_COLUMNS) != bool(hint):
                raise ValueError(f"{q.name} 追问与可提示的列不一致")
            if hint and (
                hint.matches != len(options)
                or hint.block != 1
                or hint.column != q.headers.index(hint.name) + 1
            ):
                raise ValueError(f"{q.name} 追问的列位置有误")
            expected_query = query_for(
                q,
                {
                    **{k.column: k.value for k in case.query.conditions},
                    omitted: q.keys(q.row)[omitted],
                },
            )
            if (
                record.result.ambiguous_rows != len(options)
                or not record.followup
                or not confirmed(q, record.followup, expected_query)
            ):
                raise ValueError(f"{q.name} 补充条件后没有还原正确位置")
            totals["suggested" if hint else "manual"] += 1
        elif hint or record.followup or record.result.ambiguous_rows:
            raise ValueError(f"{q.name} 不应补充条件")
        totals[case.kind] += 1
    return totals


async def run() -> Study:
    records = []
    async with (
        chromium(Settings()) as browser,
        await browser.new_context(
            offline=True,
            java_script_enabled=False,
            service_workers="block",
            viewport={"width": 1100, "height": 720},
        ) as context,
    ):
        page = await context.new_page()
        html = ""
        for case in cases("development") + cases("holdout"):
            q = case.task
            if html != q.render():
                html = q.render()
                await page.set_content(html)
            result = await lookup_page(page, case.query)
            hint = result.check.field_clarification
            followup = None
            if result.ambiguous_rows:
                reply = scripted_reply(case, hint.name if hint else None)
                followup = await lookup_page(page, reply)
            records.append(
                Record(
                    task=q.name, kind=case.kind, query=case.query, result=result, followup=followup
                )
            )
            if len(records) % 36 == 0:
                print("已执行", len(records), "条查询", flush=True)
        return Study(
            browser=browser.version, source=fingerprint_code(), fixtures=FROZEN, results=records
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path, help="在断网 Chromium 中执行并写入新文件")
    group.add_argument("--check", type=Path, help="核对现有的结构化查询与行列凭据")
    args = parser.parse_args()
    try:
        if args.check:
            data = Study.model_validate_json(args.check.read_bytes())
        else:
            if args.out.exists():
                raise ValueError("请使用新的输出文件")
            data = asyncio.run(run())
            verify(data)
            with args.out.open("x", encoding="utf-8") as out:
                print(data.model_dump_json(indent=2), file=out)
        print(data.source, dict(verify(data)))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
