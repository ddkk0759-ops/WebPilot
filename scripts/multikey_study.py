"""Run local Qwen lookups, or preflight the page and all three near misses offline."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from collections import Counter
from pathlib import Path

import httpx
from grid_cases import PAGE, Split
from grid_results import Protocol, Trial, correct, success
from grid_study import check_destination, measure, page_for
from multikey_cases import Lookup, lookups, signature

from webpilot.agent.tables import static_table
from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.lab.verify import verify
from webpilot.models import Status

FROZEN = {
    "development": "e9ad5652d0ee062c99cf590758f467e4aa4446d0e9b5bb95e163d905817c7b53",
    "holdout": "e2c54702aab1afb829a2654fd80f3142f6a5e50cb812f81628aad72faaf59428",
}


def protocol(split: Split, browser: str, source: str) -> Protocol:
    if signature(split) != FROZEN[split]:
        raise ValueError("多条件任务与原始题单不同")
    scripts = (
        "grid_cases.py",
        "grid_results.py",
        "grid_study.py",
        "multikey_cases.py",
        "multikey_study.py",
    )
    return Protocol(
        split=split,
        fixtures=FROZEN[split],
        browser=browser,
        source=source,
        runner={
            f: hashlib.sha256(Path(__file__).with_name(f).read_bytes()).hexdigest() for f in scripts
        },
    )


def position(q: Lookup) -> tuple[int, int, int]:
    return (1, q.order.index(q.row) + 2, q.headers.index(q.subject.labels[q.column]) + 1)


def audit(q: Lookup, trial: Trial) -> None:
    trial.inspect(q, "live")
    for move in trial.moves:
        if move.position is not None and (
            move.position != position(q) or not correct(move.proposal, q)
        ):
            raise ValueError(f"核验位置或回答不符 {q.name}")
        if move.outcome == "verification_failed" and correct(move.proposal, q):
            raise ValueError(f"正确回答被拒绝 {q.name}")
    if (trial.status == Status.SUCCEEDED) != success(trial, q):
        raise ValueError(f"实际答案与成功标记不符 {q.name}")


def read(path: Path, *, partial: bool = False) -> tuple[Protocol, list[Trial]]:
    content = path.read_bytes()
    if not content.endswith(b"\n"):
        raise ValueError("文件没有写完")
    head, *lines = content.splitlines()
    spec = Protocol.model_validate_json(head)
    if spec != protocol(spec.split, spec.browser, spec.source):
        raise ValueError("核验的实验脚本或条件发生变化")
    order = lookups(spec.split)
    if len(lines) > len(order) or (not partial and len(lines) != len(order)):
        raise ValueError("记录条数有误")
    trials = [Trial.model_validate_json(line) for line in lines]
    for q, trial in zip(order[: len(trials)], trials, strict=True):
        audit(q, trial)
    return spec, trials


def category(q: Lookup, proposal: str | None) -> str:
    if proposal is None:
        return "no_answer"
    value = " ".join(proposal.split())
    if value == q.answer:
        return "correct"
    for r in q.order:
        for c in range(len(q.subject.labels)):
            if q.value(r, c) == value:
                if c == q.column:
                    return "other_row"
                return "other_column" if r == q.row else "both"
    return "other"


def summarize(split: Split, records: list[Trial]) -> dict[str, object]:
    pages: Counter[str] = Counter()
    first: Counter[str] = Counter()
    for q, trial in zip(lookups(split), records, strict=True):
        if success(trial, q):
            pages[trial.html] += 1
        first[category(q, trial.moves[0].proposal if trial.moves else None)] += 1
    return {
        "tasks": len(records),
        "passed": sum(pages.values()),
        "complete_pages": sum(v == 4 for v in pages.values()),
        "first": dict(sorted(first.items())),
        "calls": sum(t.usage.calls for t in records),
        "images": sum(t.usage.images for t in records),
        "tokens": sum(t.usage.tokens for t in records),
    }


async def preflight() -> None:
    async with chromium(Settings()) as browser:
        for split in ("development", "holdout"):
            protocol(split, browser.version, fingerprint_code())
            for q in lookups(split):
                async with page_for(browser, q, "live") as session:
                    obs = await session.observe(q.goal)
                    if obs.url != PAGE or not static_table(obs) or len(obs.grid_shapes) != 1:
                        raise ValueError(f"{q.name} 页面未完全读取")
                    good = await verify(session, session.request, obs, q.answer)
                    proof = good.field_evidence
                    if (
                        not good.passed
                        or not good.independent
                        or not proof
                        or (proof.block, proof.row, proof.column) != position(q)
                    ):
                        raise ValueError(f"{q.name} 正确值的核验不一致 {good.detail}")
                    twin = q.column + (1 if q.side < 2 else -1)
                    for wrong in (
                        q.neighbor,
                        q.value(q.row, twin % 4),
                        q.value(q.row ^ 1, twin % 4),
                    ):
                        bad = await verify(session, session.request, obs, wrong)
                        if (
                            wrong not in obs.text
                            or bad.passed
                            or not bad.independent
                            or q.answer in bad.detail
                        ):
                            raise ValueError(f"{q.name} 干扰值的核验不一致")
            print(split, "48 条正例与 144 条干扰答案通过，未调用模型", flush=True)


async def collect(path: Path, split: Split, port: int, resume: bool) -> None:
    check_destination(path, port, resume)
    async with chromium(Settings()) as browser, httpx.AsyncClient(trust_env=False) as client:
        spec = protocol(split, browser.version, fingerprint_code())
        order = lookups(split)
        offset = 0
        if resume:
            saved, trials = read(path, partial=True)
            if saved != spec:
                raise ValueError("版本、浏览器或组别不一致")
            offset = len(trials)
        if offset == len(order):
            return
        config = ModelConfig(
            base_url=f"http://127.0.0.1:{port}/v1",
            model=spec.model,
            timeout_s=spec.timeout_s,
            context_window=spec.context,
            response_format=spec.response_format,
        )
        models = await client.get(config.base_url + "/models", timeout=45)
        models.raise_for_status()
        if config.model not in [item.get("id") for item in models.json()["data"]]:
            raise ValueError("本机未提供指定模型")
        with path.open("a" if resume else "x", encoding="utf-8") as output:
            if not resume:
                print(spec.model_dump_json(), file=output, flush=True)
            for i, q in enumerate(order[offset:], start=offset + 1):
                trial = await measure(browser, q, "live", config, client)
                audit(q, trial)
                print(trial.model_dump_json(), file=output, flush=True)
                print(i, q.name, trial.status, trial.usage.calls, trial.usage.tokens, flush=True)
                if any(m.outcome in {"model_http", "model_unavailable"} for m in trial.moves):
                    raise ValueError("服务异常，已保留当前记录，检查后从下一题续跑")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    opt = parser.add_mutually_exclusive_group(required=True)
    opt.add_argument("--preflight", action="store_true", help="断网核对两组中的正反例")
    opt.add_argument("--check", type=Path, help="离线核对已有记录")
    opt.add_argument("--out", type=Path, help="调用本机模型并新建文件")
    opt.add_argument("--resume", type=Path, help="调用本机模型续跑中断的任务")
    parser.add_argument("--split", choices=list(FROZEN))
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if args.check or args.preflight:
        if args.split or args.port is not None:
            parser.error("不需要题组和端口")
    elif not args.split or not args.port:
        parser.error("请指定题组和本地端口")
    if args.preflight:
        asyncio.run(preflight())
        return
    path = args.check or args.out or args.resume
    if not args.check:
        asyncio.run(collect(path, args.split, args.port or 0, bool(args.resume)))
    header, rows = read(path)
    print(header.split, header.source)
    print(json.dumps(summarize(header.split, rows), indent=2))


if __name__ == "__main__":
    main()
