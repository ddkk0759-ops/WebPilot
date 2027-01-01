"""A development retest with the same six absent and six ordinary library pages.

Use the original environment, model planner, evidence recorder and independent
verifier. Filter the fixed schedule before capture, without reading outcomes.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path

import httpx
import reproduce
import reveal_study as study
from library_variant import SEEDS, Sample, schedule

from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.models import Schema
from webpilot.web.trace import read_trace

BASE = Path(__file__).resolve().parents[1] / "reports/reveal-v4-rows"


def cases() -> list[Sample]:
    return [s for s in schedule(SEEDS) if s.variant in {"absent", "native"}]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Plan(Schema):
    runner: str
    source: str
    reference: str
    library: study.Protocol
    order: list[str]


def plan(source: str) -> Plan:
    initial = study.Protocol.model_validate_json((BASE / "protocol.json").read_bytes())
    if (
        initial.harness != study.harness()
        or initial.seeds != SEEDS
        or initial.policy != "model"
        or initial.code != reproduce.V4_ROWS
        or initial.model != ModelConfig().model
    ):
        raise ValueError("原始图书馆环境与预设不同")
    return Plan(
        runner=digest(Path(__file__)),
        source=source,
        reference=digest(BASE / "samples.jsonl"),
        library=initial.model_copy(update={"code": source}),
        order=[s.key for s in cases()],
    )


def compare_start(folder: Path, case: Sample) -> None:
    old, prior = read_trace(BASE / (case.key + ".zip"))
    new, now = read_trace(folder / (case.key + ".zip"))
    a, b = prior[0].observation, now[0].observation
    if (
        old.request != new.request
        or a.model_dump() != b.model_dump()
        or not a.preview
        or a.preview != b.preview
        or not prior[0].context
        or not now[0].context
    ):
        raise ValueError("复测的指令、初始页面或图像不同 " + case.key)


def scores(folder: Path, spec: Plan, *, partial: bool = False) -> list[study.Score]:
    if spec != plan(spec.source):
        raise ValueError("复测版本、环境或实验顺序不同")
    file = (folder / "samples.jsonl").read_bytes()
    if file and not file.endswith(b"\n"):
        raise ValueError("样本记录不完整")
    samples = [study.SampleData.model_validate_json(s) for s in file.splitlines()]
    tasks = cases()
    if len(samples) > len(tasks) or (not partial and len(samples) != len(tasks)):
        raise ValueError("复测样本数与计划不符")
    if len({s.run_id for s in samples}) != len(samples):
        raise ValueError("复测运行编号重复")
    result = []
    for case, row in zip(tasks[: len(samples)], samples, strict=True):
        result.append(study.assess(folder, spec.library, case, row))
        compare_start(folder, case)
    return result


def save(path: Path, data: object) -> None:
    with path.open("x", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def check(folder: Path) -> None:
    spec = Plan.model_validate_json((folder / "protocol.json").read_bytes())
    with reproduce.prepared_source(spec.source) as src:
        reproduce.verify_source(spec.source, src)
    study.load(BASE)
    computed = [s.model_dump(mode="json") for s in scores(folder, spec)]
    if json.loads((folder / "scores.json").read_bytes()) != computed:
        raise ValueError("复测评分不符")
    print("已核对 12 组指令、页面、轨迹和独立终态")


async def capture(folder: Path, port: int, resume: bool) -> None:
    if not 1 <= port <= 65535:
        raise ValueError("请指定本机端口")
    spec = plan(fingerprint_code())
    settings = Settings(model=ModelConfig(base_url=f"http://127.0.0.1:{port}/v1"))
    study.load(BASE)
    protocol = folder / "protocol.json"
    path = folder / "samples.jsonl"
    async with chromium(settings) as browser, httpx.AsyncClient(trust_env=False) as client:
        if browser.version != spec.library.browser:
            raise ValueError("浏览器已变化")
        if resume:
            if spec != Plan.model_validate_json(protocol.read_bytes()):
                raise ValueError("复测协议已改变")
            done = len(scores(folder, spec, partial=True))
        else:
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=False)
            save(protocol, spec.model_dump(mode="json"))
            path.touch(exist_ok=False)
            done = 0
        for i, case in enumerate(cases()[done:], done + 1):
            row = await study.collect(folder, spec.library, case, browser, settings, client)
            score = study.assess(folder, spec.library, case, row)
            compare_start(folder, case)
            with path.open("ab") as f:
                f.write(row.model_dump_json().encode() + b"\n")
                f.flush()
                os.fsync(f.fileno())
            print(
                i,
                case.key,
                "通过" if score.passed else score.error,
                score.calls,
                "次调用",
                flush=True,
            )
    save(folder / "scores.json", [s.model_dump(mode="json") for s in scores(folder, spec)])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path)
    group.add_argument("--check", type=Path)
    p.add_argument("--port", type=int, default=8181)
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    if args.out:
        asyncio.run(capture(args.out, args.port, args.resume))
    else:
        check(args.check)


if __name__ == "__main__":
    main()
