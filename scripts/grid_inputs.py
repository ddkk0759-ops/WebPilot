"""Rebuild first model inputs in offline Chromium without issuing inference requests."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
from pathlib import Path

import httpx
from grid_cases import Question, Split, Start, digest, schedule
from grid_results import Protocol, Trial, protocol, read
from grid_study import measure
from playwright.async_api import Browser
from pydantic import BaseModel, ConfigDict, Field

from webpilot.browser.session import chromium
from webpilot.config import ModelConfig, Settings
from webpilot.eval.benchmark import fingerprint_code


class FirstInput(BaseModel):
    """Context is recorded separately from the goal, as in Move.from_step."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id: str
    start: Start
    context: str = Field(min_length=1, max_length=8000)
    image: str | None = Field(pattern=r"^[a-f0-9]{64}$")


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run: Protocol
    system: str = Field(min_length=1, max_length=4000)
    items: list[FirstInput]

    def match(self, header: Protocol, rows: list[Trial]) -> None:
        """Check the reconstructed context and JPEG against the original step hashes."""
        if header != self.run or len(rows) != len(schedule(header.split)):
            raise ValueError("题组、版本或记录数量不一致")
        for item, row in zip(self.items, rows, strict=True):
            index = int(row.start == "neighbor")
            if len(row.moves) <= index or row.moves[index].usage.calls != 1:
                raise ValueError(f"{row.id} 缺少第一次模型请求")
            reference = row.moves[index]
            if (
                (item.id, item.start) != (row.id, row.start)
                or digest(item.context) != reference.context
                or item.image != reference.image
            ):
                raise ValueError(f"{row.id} {row.start} 的输入与归档不一致")


class Captured(Exception):
    """Stop execution at the in-process transport, before returning any decision."""

    def __init__(self, system: str, item: FirstInput):
        super().__init__(item.id)
        self.system = system
        self.item = item


async def capture(
    browser: Browser, q: Question, start: Start, config: ModelConfig
) -> tuple[str, FirstInput]:
    def intercept(request: httpx.Request) -> httpx.Response:
        messages = json.loads(request.content)["messages"]
        if [m["role"] for m in messages] != ["system", "user"]:
            raise ValueError("首轮消息角色不符")
        text = messages[1]["content"]
        image = None
        if isinstance(text, list):
            if [part["type"] for part in text] != ["text", "image_url"]:
                raise ValueError("图像消息结构不符")
            uri = text[1]["image_url"]["url"]
            prefix = "data:image/jpeg;base64,"
            if not uri.startswith(prefix):
                raise ValueError("截图只能是内嵌 JPEG")
            image = hashlib.sha256(base64.b64decode(uri[len(prefix) :], validate=True)).hexdigest()
            text = text[0]["text"]
        goal = "用户目标 " + json.dumps(q.goal, ensure_ascii=False) + "\n"
        if not isinstance(text, str) or not text.startswith(goal):
            raise ValueError("模型收到的题目与原题不一致")
        item = FirstInput(id=q.name, start=start, context=text[len(goal) :], image=image)
        raise Captured(messages[0]["content"], item)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(intercept), trust_env=False
    ) as client:
        try:
            await measure(browser, q, start, config, client)
        except Captured as result:
            return result.system, result.item
    raise ValueError("没有捕获到模型输入")


async def rebuild(split: Split) -> Inputs:
    data = []
    systems = set()
    async with chromium(Settings()) as browser:
        spec = protocol(split, browser.version, fingerprint_code())
        config = ModelConfig(
            base_url="http://127.0.0.1:1/v1",
            model=spec.model,
            context_window=spec.context,
            timeout_s=spec.timeout_s,
            response_format=spec.response_format,
        )
        for q, start in schedule(split):
            system, item = await capture(browser, q, start, config)
            systems.add(system)
            data.append(item)
    if len(systems) != 1:
        raise ValueError("同一版本的固定系统提示发生变化")
    return Inputs(run=spec, system=systems.pop(), items=data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, help="本版本完整的读表 JSONL 记录")
    parser.add_argument("--out", type=Path, help="用 Chromium 在本机重建输入，写入新文件")
    parser.add_argument("--check", type=Path, help="直接校验已有输入，不启动浏览器")
    args = parser.parse_args()
    if bool(args.out) == bool(args.check):
        parser.error("请指定 --out 或 --check 中的一种")
    try:
        header, rows = read(args.trace)
        if args.check:
            inputs = Inputs.model_validate_json(args.check.read_bytes())
        else:
            if header.source != fingerprint_code() or args.out.exists():
                raise ValueError("请使用记录对应的版本并指定未占用的输出路径")
            inputs = asyncio.run(rebuild(header.split))
        inputs.match(header, rows)
        if args.out:
            with args.out.open("x", encoding="utf-8") as out:
                print(inputs.model_dump_json(indent=2), file=out)
        print(f"{len(rows)} 份首轮上下文和随附图像的摘要一致，未调用模型")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
