"""Replay fixed proposals against the real Chromium verifier with all network routes local."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

from field_cases import Case, cases
from playwright.async_api import Browser, Route

from webpilot.browser.network import Network
from webpilot.browser.session import BrowserSession, chromium
from webpilot.config import Settings
from webpilot.lab.verify import verify
from webpilot.models import FieldQuery, Mode, Policy, RowCondition, RunRequest

ROOT = Path(__file__).resolve().parents[1]
RECORDS = ROOT / "reports" / "field-v6" / "records.json"
FIXTURES = "8a5b20418ded85115c068dc0bcfc8107775d59b755db6fad13b5c0019d9b9d2a"
ORIGIN = "https://reading.example"
URL = ORIGIN + "/schedule"
Row = dict[str, Any]


def fixture_hash(batch: list[Case]) -> str:
    content = json.dumps([asdict(case) for case in batch], sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


async def measure(browser: Browser, case: Case) -> Row:
    async def serve(route: Route) -> None:
        if route.request.url != URL or route.request.method != "GET":
            await route.abort()
            return
        await route.fulfill(body=case.html, content_type="text/html; charset=utf-8")

    where = RowCondition(column=case.where[0], value=case.where[1]) if case.where else None
    request = RunRequest(
        start_url=URL,
        policy=Policy.MODEL,
        mode=Mode.DOM,
        record=False,
        goal=f"只返回{where.value if where else ''}的{case.field}原文。",
        verify_field=FieldQuery(name=case.field, where=where),
    )
    async with await browser.new_context(
        viewport={"width": 1100, "height": 720}, offline=True, service_workers="block"
    ) as context:
        await context.route("**/*", serve)
        session = BrowserSession(context, Network(None, (ORIGIN,)), request)
        await session.start(URL)
        obs = await session.observe(request.goal)
        if case.update:
            await session.page.locator("#target").evaluate(
                "(el, value) => { el.innerText = value; }", case.update
            )
        text_hit = case.proposal in await session.page.locator("body").inner_text()
        check = await verify(session, request, obs, case.proposal)
        result = "abstain" if not check.independent else "accept" if check.passed else "reject"
        return {
            "id": case.key,
            "proposal": case.proposal,
            "expected": case.expected,
            "text_hit": text_hit,
            "actual": result,
            "detail": check.detail,
            "position": check.field_evidence.model_dump() if check.field_evidence else None,
        }


def summarize(rows: list[Row]) -> Row:
    summary: Row = {}
    for expected in ("accept", "reject", "abstain"):
        bucket = [row for row in rows if row["expected"] == expected]
        counts = Counter(row["actual"] for row in bucket)
        summary[expected] = {
            "total": len(bucket),
            "text_hits": sum(row["text_hit"] for row in bucket),
            "field_check": {key: counts[key] for key in ("accept", "reject", "abstain")},
        }
    return summary


async def study() -> Row:
    batch = cases()
    if fixture_hash(batch) != FIXTURES:
        raise ValueError("这组题与预先记录的题目摘要不符")
    async with chromium(Settings()) as browser:
        rows = [await measure(browser, case) for case in batch]
    return {"format": 1, "fixtures": FIXTURES, "summary": summarize(rows), "rows": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description="在断网 Chromium 中复核 72 个固定回答，不调用模型")
    parser.add_argument("--out", type=Path, help="另存为新的 JSON 文件，省略时与归档逐条比对")
    args = parser.parse_args()
    if args.out and args.out.exists():
        parser.error("输出文件已存在，请换用新路径")
    report = asyncio.run(study())
    for kind, scores in report["summary"].items():
        print(kind, scores)
    if args.out:
        with args.out.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    elif report != json.loads(RECORDS.read_text("utf-8")):
        parser.error("复测结果与已归档记录不一致，可用 --out 保存新结果，逐题核对")
    else:
        print("复测结果与全部归档记录一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
