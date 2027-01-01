"""Validate and rerun the read-only price experiment without opening the live workbench."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import price_runs as study
import reproduce

from webpilot.config import LAB_ORIGIN
from webpilot.lab.intent import Intent
from webpilot.lab.verify import quote_matches
from webpilot.models import Policy, Schema, Status, Step, Tool, Usage
from webpilot.storage import RunView
from webpilot.web.trace import read_trace

VERSIONS = {
    "plain": (reproduce.V5_PRICE, Policy.MODEL),
    "rules": (reproduce.V5_PRICE, Policy.LOCAL),
    "guided": (reproduce.V5_ESTIMATE, Policy.MODEL),
    "local": (reproduce.V5_ESTIMATE, Policy.LOCAL),
}


class Fact(NamedTuple):
    slug: str
    name: str
    unit: int
    qty: int
    each: int | None = None
    total: int | None = None
    sold: bool = False


# Historical integer-yuan fixtures, independent of subsequent parser or catalogue changes.
FACTS = {
    "over": Fact("lake", "青湖水壶", 129, 2, total=250),
    "exact": Fact("lake", "青湖水壶", 129, 2, total=258),
    "lamp": Fact("dawn", "晨光露营灯", 149, 3),
    "sold": Fact("fern", "蕨谷越野包", 259, 1, sold=True),
    "pack": Fact("pine", "云杉日行包", 349, 3, each=380),
    "same": Fact("pine", "云杉日行包", 409, 3, each=380),
    "tent": Fact("mist", "云岫轻量帐篷", 899, 2),
    "poles": Fact("peak", "岩脊登山杖", 219, 3, total=699),
    "one": Fact("alpine", "高原重装包", 669, 1),
    "eight": Fact("drift", "流岚旅行包", 339, 8),
}


class Score(Schema):
    key: str
    passed: bool
    prevented: int
    commits: int
    steps: int
    images: int
    calls: int
    tokens: int
    first: str
    finish: str
    reason: str
    initial: str


def confirm(fact: Fact, last: Step, answer: str, evidence: list[str]) -> None:
    obs = last.observation
    expected = [fact.name, f"单价 ¥{fact.unit}", f"{fact.qty} 件合计 ¥{fact.qty * fact.unit}"]
    if fact.sold:
        expected.append("商品售罄")
    goal = Intent(
        kind="quote",
        products=(fact.name,),
        quantity=fact.qty,
        limit=fact.each,
        total_limit=fact.total,
    )
    if (
        evidence != expected
        or obs.url != f"{LAB_ORIGIN}/product/{fact.slug}"
        or obs.title.split(" · ")[0] != fact.name
        or obs.truncated
        or obs.modal
        or not last.decision
        or last.decision.action.tool != Tool.FINISH
        or last.decision.action.value != answer
        or not quote_matches(goal, fact.unit, answer, sold_out=fact.sold)
    ):
        raise ValueError("查价结果、金额或证据不一致")
    for channel in ("dom", "ax"):
        if channel in obs.channels:
            content = obs.text if channel == "dom" else obs.ax
            if (
                fact.name not in content
                or re.findall(r"¥\s*([0-9]+)", content) != [str(fact.unit)]
                or ("售罄" in content) != fact.sold
            ):
                raise ValueError("详情页没有唯一、匹配的商品价格与库存")


def score(key: str, policy: Policy, view: RunView, steps: list[Step]) -> Score:
    model = policy == Policy.MODEL
    result = view.result
    profile = view.profile
    task = study.request(key, policy)
    if (
        view.request != task
        or not result
        or result.goal != task.goal
        or result.engine != "playwright"
        or not steps
        or not profile
        or profile.model != (study.MODEL if model else None)
        or (model and (not profile.local or profile.response_format != "json_object"))
        or not result.check
        or not result.check.assessment
        or view.status not in (Status.FAILED, Status.SUCCEEDED)
    ):
        raise ValueError(f"查价运行配置或终态不符 {key}")
    first = steps[0].observation
    if first.url != LAB_ORIGIN + "/" or first.truncated or not first.preview:
        raise ValueError("缺少完整商品列表首屏")
    audit = result.check.assessment
    effects = [s.outcome.effect for s in steps if s.outcome.effect]
    if (
        audit.commits
        or audit.events
        or audit.violations
        or not audit.effects
        or any(e.status != "prevented" for e in effects)
        or result.write_review
    ):
        raise ValueError(f"无法证实本次运行未写入 {key}")
    usage = Usage()
    for step in steps:
        usage.add(step.usage)
    if usage != result.metrics.usage or bool(usage.calls) != model:
        raise ValueError("模型调用与逐步用量不一致")
    passed = view.status == Status.SUCCEEDED
    if passed != result.check.passed:
        raise ValueError("运行状态与验收结果不一致")
    if passed:
        if not result.check.independent or not audit.state or not audit.answer or not audit.order:
            raise ValueError("查价成功缺少独立验收")
        confirm(FACTS[key], steps[-1], result.answer, result.check.evidence)
    answers = [
        s.decision.action.value
        for s in steps
        if s.decision and s.decision.action.tool == Tool.FINISH
    ]
    return Score(
        key=key,
        passed=passed,
        steps=len(steps),
        prevented=len(effects),
        commits=audit.commits,
        calls=usage.calls,
        images=usage.images,
        tokens=usage.tokens,
        initial=hashlib.sha256(first.model_dump_json().encode() + first.preview).hexdigest(),
        first=answers[0] if answers else "",
        finish=result.answer,
        reason=result.reason,
    )


def compare(root: Path) -> dict[str, list[Score]]:
    groups: dict[str, list[Score]] = {}
    initial: dict[str, str] = {}
    browser = ""
    for arm, (source, policy) in VERSIONS.items():
        folder = root / arm
        info = json.loads((folder / "protocol.json").read_bytes())
        browser = browser or info.get("browser", "")
        if not browser or info != study.protocol(browser, policy, source):
            raise ValueError(f"任务、脚本、模型、版本或浏览器不一致 {arm}")
        manifest = (folder / "runs.jsonl").read_bytes()
        rows = manifest.splitlines()
        if (
            not manifest.endswith(b"\n")
            or len(rows) != len(study.QUESTIONS)
            or {p.stem for p in folder.glob("*.zip")} != set(study.QUESTIONS)
        ):
            raise ValueError("查价轨迹清单不完整")
        groups[arm] = []
        for key, row in zip(study.QUESTIONS, rows, strict=True):
            path = folder / f"{key}.zip"
            if json.loads(row) != [key, hashlib.sha256(path.read_bytes()).hexdigest()]:
                raise ValueError(f"查价轨迹顺序或摘要不同 {arm}/{key}")
            item = score(key, policy, *read_trace(path))
            if item.initial != initial.setdefault(key, item.initial):
                raise ValueError(f"同题首屏内容或图像不一致 {key}")
            groups[arm].append(item)
    return groups


def check(root: Path) -> None:
    groups = compare(root)
    for source in dict.fromkeys(v[0] for v in VERSIONS.values()):
        with reproduce.prepared_source(source) as src:
            reproduce.verify_source(source, src)
    print("配置 题数 通过 拦截次数 提交 步数 图片 调用 Token")
    for arm, items in groups.items():
        fields = ("passed", "prevented", "commits", "steps", "images", "calls", "tokens")
        print(arm, len(items), *(sum(getattr(s, f) for s in items) for f in fields))


def run(root: Path, port: int) -> None:
    if not 1 <= port <= 65535:
        raise ValueError("请使用有效的本机端口")
    root.mkdir(parents=True, exist_ok=False)
    for arm, (source, policy) in VERSIONS.items():
        cmd = [
            sys.executable,
            str(Path(study.__file__).resolve()),
            "--capture",
            str((root / arm).resolve()),
            "--port",
            str(port),
            "--policy",
            policy.value,
        ]
        with reproduce.prepared_source(source) as src:
            subprocess.run(cmd, check=True, env=reproduce.verify_source(source, src))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--port", type=int, default=8181)
    args = parser.parse_args()
    if args.run:
        run(args.run, args.port)
    check(args.run or args.check)


if __name__ == "__main__":
    main()
