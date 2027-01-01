"""Reconstruct first model messages through an offline HTTP transport, without inference."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from grid_cases import digest
from grid_inputs import FirstInput, capture
from grid_results import Protocol, Trial
from multikey_cases import lookups
from multikey_study import protocol, read
from pydantic import BaseModel, ConfigDict, Field

from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code


class Messages(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run: Protocol
    system: str = Field(min_length=1, max_length=4000)
    items: list[FirstInput]

    def compare(self, header: Protocol, traces: list[Trial]) -> None:
        order = lookups(header.split)
        if self.run != header or len(self.items) != len(order) or len(traces) != len(order):
            raise ValueError("题单、版本或请求数量不同")
        for q, item, trial in zip(order, self.items, traces, strict=True):
            if (
                item.id != q.name
                or trial.id != q.name
                or item.start != "live"
                or not trial.moves
                or trial.moves[0].usage.calls != 1
                or digest(item.context) != trial.moves[0].context
                or item.image != trial.moves[0].image
            ):
                raise ValueError(f"首轮输入或截图摘要不同 {q.name}")


async def recover(spec: Protocol) -> Messages:
    inputs = []
    systems = set()
    async with chromium(Settings()) as browser:
        if protocol(spec.split, browser.version, fingerprint_code()) != spec:
            raise ValueError("需要对应的浏览器和代码版本")
        config = ModelConfig(
            base_url="http://127.0.0.1:1/v1",
            model=spec.model,
            context_window=spec.context,
            timeout_s=spec.timeout_s,
            response_format=spec.response_format,
        )
        for q in lookups(spec.split):
            system, item = await capture(browser, q, "live", config)
            inputs.append(item)
            systems.add(system)
    if len(systems) != 1:
        raise ValueError("同一版本的固定系统消息发生变化")
    return Messages(run=spec, system=systems.pop(), items=inputs)


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("trace", type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="从相同代码与浏览器重新生成消息，写入新文件")
    mode.add_argument("--check", type=Path, help="仅核对已有的首轮上下文和截图摘要")
    args = cli.parse_args()
    try:
        spec, trials = read(args.trace)
        if args.out:
            if args.out.exists():
                raise ValueError("请指定新文件")
            inputs = asyncio.run(recover(spec))
        else:
            inputs = Messages.model_validate_json(args.check.read_bytes())
        inputs.compare(spec, trials)
        if args.out:
            with args.out.open("x", encoding="utf-8") as stream:
                print(inputs.model_dump_json(indent=2), file=stream)
        print(f"复核 {len(trials)} 道题的首轮上下文和截图摘要，未调用模型")
    except (OSError, ValueError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
