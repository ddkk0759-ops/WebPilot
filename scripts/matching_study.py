"""Compare repeated --where arguments using fixed replies in offline Chromium."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from matching_cases import Example, examples, manifest
from playwright.async_api import Browser, Route

from webpilot import cli
from webpilot.browser.network import Network
from webpilot.browser.session import BrowserSession, chromium
from webpilot.config import Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.lab.verify import verify
from webpilot.models import RunRequest

SITE = "https://matches.example"
URL = SITE + "/catalog"
MANIFEST = "bb677579ea7cfe62826ae2b03577db673a76d4b143f5de1e618231454791705d"
DATA = Path(__file__).resolve().parents[1] / "reports/matching-v6"
Row = dict[str, Any]


def request_for(case: Example) -> RunRequest:
    args = cli.parser().parse_args(
        [
            "run",
            "--start-url",
            URL,
            "--mode",
            "dom",
            "--policy",
            "model",
            "--goal",
            case.goal,
            "--no-record",
            "--no-history",
            *case.options,
        ]
    )
    return RunRequest(
        start_url=args.start_url,
        goal=args.goal,
        mode=args.mode,
        policy=args.policy,
        record=False,
        verify_field=cli.field_query(args.verify_field, args.where),
    )


async def measure(browser: Browser, case: Example) -> Row:
    async def serve(route: Route) -> None:
        if route.request.method == "GET" and route.request.url == URL:
            await route.fulfill(content_type="text/html; charset=utf-8", body=case.html)
        else:
            await route.abort()

    req = request_for(case)
    if req.verify_field is None:
        raise ValueError("字段核验没有启用")
    query = req.verify_field.model_dump(mode="json")["where"]
    filters = query if isinstance(query, list) else [query]

    async with await browser.new_context(
        viewport={"width": 1100, "height": 720}, offline=True, service_workers="block"
    ) as context:
        await context.route("**/*", serve)
        session = BrowserSession(context, Network(None, (SITE,)), req)
        await session.start(URL)
        obs = await session.observe(req.goal)
        if case.change:
            await session.page.locator("#change").evaluate(
                "(el, value) => { el.innerText = value; }", case.change
            )
        check = await verify(session, req, obs, case.proposal)
        proof = check.field_evidence
        return {
            "id": case.id,
            "conditions": [[item["column"], item["value"]] for item in filters],
            "proposal": case.proposal,
            "passed": check.passed,
            "independent": check.independent,
            "position": [proof.row, proof.column] if proof else None,
            "clarification": check.model_dump(mode="json").get("field_clarification"),
        }


def result(row: Row) -> str:
    if row["independent"]:
        return "accept" if row["passed"] else "reject"
    return "clarify" if row["clarification"] else "unknown"


def score(rows: list[Row]) -> Row:
    matrix: dict[str, Counter[str]] = {}
    lost = extra = exact = 0
    for row, case in zip(rows, examples(), strict=True):
        if row["id"] != case.id or row["proposal"] != case.proposal:
            raise ValueError("回答或题目顺序不一致")
        if (
            row["passed"] != (row["position"] is not None)
            or (row["passed"] and not row["independent"])
            or (row["clarification"] and row["independent"])
        ):
            raise ValueError("核验结论与证据不一致")
        wanted = [list(condition) for condition in case.conditions]
        lost += int(row["conditions"] != wanted)
        delivered = result(row)
        matrix.setdefault(case.expected, Counter())[delivered] += 1
        suggestion = row["clarification"]
        label = suggestion["name"] if suggestion else None
        expected_position = list(case.position) if case.position else None
        correct = (
            delivered == case.expected
            and label == case.ask
            and row["position"] == expected_position
        )
        exact += int(correct and row["conditions"] == wanted)
        extra += int(delivered == "accept" and not correct)
    return {
        "total": len(rows),
        "conditions_changed": lost,
        "false_accept": extra,
        "exact": exact,
        "by_expected": {k: dict(c) for k, c in matrix.items()},
    }


async def run() -> Row:
    if manifest() != MANIFEST:
        raise ValueError("题目已变化")
    source = await asyncio.to_thread(Path(cli.__file__).read_bytes)
    engine = await asyncio.to_thread(fingerprint_code)
    async with chromium(Settings()) as browser:
        rows = [await measure(browser, case) for case in examples()]
        return {
            "manifest": MANIFEST,
            "browser": browser.version,
            "engine": engine,
            "cli": hashlib.sha256(source).hexdigest(),
            "scores": score(rows),
            "rows": rows,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="另存新文件。默认复查新版全部结果")
    args = parser.parse_args()
    if args.out and args.out.exists():
        parser.error("请选择未占用的输出路径")
    data = asyncio.run(run())
    print(json.dumps(data["scores"], ensure_ascii=False))
    if args.out:
        with args.out.open("x", encoding="utf-8") as out:
            print(json.dumps(data, ensure_ascii=False, indent=2), file=out)
    else:
        reference = json.loads((DATA / "after.json").read_text("utf-8"))
        if data["rows"] != reference["rows"] or data["scores"] != reference["scores"]:
            raise SystemExit("新版结果与归档有差异")


if __name__ == "__main__":
    main()
