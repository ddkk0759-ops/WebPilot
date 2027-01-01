"""Inspect click targets in several projections of the same real BrowserGym state.

The environment generates the instruction. No correct selector or page-internal
reward state is queried. The browser receives at most one click per episode.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import sys
from html import escape
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

from PIL import Image
from pydantic import Field
from reproduce import study_version

from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.gym import check_gym
from webpilot.eval.gym_worker import observation, read_dom, render
from webpilot.eval.miniwob import FIXTURE_SHA256, fixture_digest, translate
from webpilot.models import Action, Element, Mode, Observation, Schema, Tool

ROOT = Path(__file__).resolve().parents[1]
SHOWCASE = ROOT / "scripts/showcase"
MODES = (Mode.AX, Mode.DOM, Mode.AUTO)
CASES = ("click-link", "click-button")
SEEDS = (13, 27, 95, 19, 53, 81)


class Capture(Schema):
    task: Literal["click-link", "click-button"]
    seed: int
    goal: str
    jpeg: str = Field(max_length=500_000)
    dom: dict[str, Any]
    ax: list[dict[str, Any]]
    bounds: dict[str, list[float]]
    tags: dict[str, dict[str, str]]
    clicked: str | None = None
    reward: float | None = None
    terminated: bool = False

    @property
    def target(self) -> str:
        template = {
            "click-link": r'Click on the link "([^"]+)"\.',
            "click-button": r'Click on the "([^"]+)" button\.',
        }[self.task]
        match = re.fullmatch(template, self.goal)
        if not match:
            raise ValueError("未识别环境生成的目标")
        return match[1]

    @property
    def role(self) -> str:
        return self.task.removeprefix("click-")

    def matches(self, obs: Observation) -> list[Element]:
        return [
            el
            for el in obs.elements
            if el.role == self.role and el.name == self.target and not el.disabled
        ]

    def project(self) -> dict[Mode, Observation]:
        with Image.open(io.BytesIO(base64.b64decode(self.jpeg, validate=True))) as img:
            if img.format != "JPEG" or max(img.size) > 2048:
                raise ValueError("无效的任务截图")
            shape = (img.height, img.width, 3)
            img.verify()
        raw = {
            "screenshot": SimpleNamespace(shape=shape),
            "axtree_object": {"nodes": self.ax},
            "extra_element_properties": {bid: {"bbox": b} for bid, b in self.bounds.items()},
        }
        return {mode: observation(raw, self.dom, self.task, mode) for mode in MODES}


class Experiment(Schema):
    core: str
    fixtures: str
    pages: list[Capture]


TAG_DETAILS = """() => Object.fromEntries([...document.querySelectorAll('[bid]')].map(el => [
    el.getAttribute('bid'), { tag: el.localName, role: el.getAttribute('role') || '',
        cursor: getComputedStyle(el).cursor }
]))"""


def sample(env: Any, task: str, seed: int) -> Capture:
    raw, _ = env.reset(seed=seed)
    page = env.unwrapped.page
    dom = read_dom(page)
    metadata = page.evaluate(TAG_DETAILS)
    bids = {d["bid"] for d in dom["nodes"]}
    nodes = [
        {
            k: v
            for k, v in node.items()
            if k in {"ignored", "role", "browsergym_id", "name", "value"}
        }
        for node in raw["axtree_object"]["nodes"]
    ]
    boxes = {
        bid: props["bbox"]
        for bid, props in raw["extra_element_properties"].items()
        if bid in bids and props.get("bbox")
    }
    live = {mode: observation(raw, dom, task, mode) for mode in MODES}
    auto = live[Mode.AUTO]
    item = Capture(
        task=task,
        seed=seed,
        goal=raw["goal"],
        jpeg=render(page, auto, raw, annotate=False),
        dom=dom,
        ax=nodes,
        bounds=boxes,
        tags={bid: metadata[bid] for bid in bids},
    )
    if live != item.project():
        raise ValueError("精简后的观测无法复原在线候选")
    choices = item.matches(auto)
    if len(choices) == 1:
        chosen = choices[0]
        encoded = translate(Action(tool=Tool.CLICK, target=chosen.id), auto)
        _, reward, done, _, _ = env.step(encoded)
        item.clicked = chosen.ref
        item.reward = float(reward)
        item.terminated = bool(done)
    return item


def collect() -> Experiment:
    directory = check_gym()
    digest = fixture_digest(directory)
    if digest != FIXTURE_SHA256:
        raise ValueError("MiniWoB++ 本地文件与评测版本不符")
    os.environ["MINIWOB_URL"] = directory.as_uri() + "/"
    import gymnasium as gym
    from browsergym.core.action.highlevel import HighLevelActionSet

    import_module("browsergym.miniwob")  # Registers the environments with gymnasium.
    actions = HighLevelActionSet(subsets=["bid"], multiaction=False, strict=True)
    pages = []
    for task in CASES:
        for seed in SEEDS:
            env = gym.make(
                f"browsergym/miniwob.{task}",
                headless=True,
                tags_to_mark="all",
                action_mapping=actions.to_python_code,
            )
            try:
                item = sample(env, task, seed)
                pages.append(item)
            finally:
                env.close()
            counts = [len(item.matches(obs)) for obs in item.project().values()]
            print(task, seed, item.target, counts, item.reward, file=sys.stderr, flush=True)
    return Experiment(core=fingerprint_code(), fixtures=digest, pages=pages)


def validate(experiment: Experiment) -> None:
    if experiment.fixtures != FIXTURE_SHA256 or not study_version(experiment.core):
        raise ValueError("本地任务版本或候选提取版本不一致")
    pairs = [(item.task, item.seed) for item in experiment.pages]
    if pairs != [(task, seed) for task in CASES for seed in SEEDS]:
        raise ValueError("预期的测试格子不完整或重复")
    for page in experiment.pages:
        obs = page.project()
        candidates = page.matches(obs[Mode.AUTO])
        if len(candidates) == 1:
            if page.clicked != candidates[0].ref or page.reward is None:
                raise ValueError("记录的动作与重新提取的目标不同")
        elif page.clicked is not None or page.reward is not None or page.terminated:
            raise ValueError("目标不唯一时不应执行动作")


def details(page: Capture) -> dict[str, Any]:
    views = {}
    projections = page.project()
    for mode, obs in projections.items():
        controls = []
        matched = page.matches(obs)
        for el in obs.elements:
            meta = page.tags[el.ref]
            node = next(
                (
                    n
                    for n in page.ax
                    if str(n.get("browsergym_id")) == el.ref and not n.get("ignored")
                ),
                {},
            )
            controls.append(
                {
                    "id": el.id,
                    "name": el.name,
                    "role": el.role,
                    "target": el in matched,
                    "box": el.box.model_dump() if el.box else None,
                    "tag": meta["tag"],
                    "cursor": meta["cursor"],
                    "axRole": node.get("role", {}).get("value", ""),
                    "axName": node.get("name", {}).get("value", ""),
                }
            )
        views[mode.value] = {"controls": controls, "hits": len(matched)}
    auto = projections[Mode.AUTO]
    return {
        "task": page.task,
        "seed": page.seed,
        "goal": page.goal,
        "target": page.target,
        "jpeg": page.jpeg,
        "width": auto.width,
        "height": auto.height,
        "ax": projections[Mode.AX].ax,
        "text": projections[Mode.DOM].text,
        "views": views,
        "reward": page.reward,
        "terminated": page.terminated,
    }


def report(experiment: Experiment) -> str:
    validate(experiment)
    lines = [
        "# BrowserGym · 点击目标能否进入候选列表",
        "",
        "[观察同一页的三种候选](../../docs/targets.html)　·　[原始观测](snapshots.json)　·　[采集与核对脚本](../../scripts/target_study.py)",
        "",
        "对每个任务和种子只初始化一次浏览器环境，保存一份 DOM、可访问性树节点、控件边界和原始视口截图。"
        "将同一状态交给 WebPilot 的 AX、DOM 和自动三种控件提取逻辑。"
        "采集时对比原始输入和存档重建出的完整观察对象，要求三种模式均一致。",
        "",
        "目标名称来自环境生成的英文指令。若至少一个可用控件的角色与目标类型一致、名称与指令完全相同，记为找到。"
        "只有自动组中匹配项唯一时，脚本才按对应的 BrowserGym 编号实际点击一次，记录环境终止状态与奖励。"
        "这里测量的是指定两类页面上候选列表对目标的覆盖情况，没有调用模型，也不估计点击精度或一般网页成功率。",
        "",
        "| 任务 | 种子 | 目标 | 标签 | AX 角色 | AX | DOM | 自动 | 自动组奖励 |",
        "| --- | ---: | --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    totals: dict[str, list[int]] = {task: [0] * (len(MODES) + 1) for task in CASES}
    for page in experiment.pages:
        view = details(page)
        rows = view["views"]
        target: dict[str, Any] = next((e for e in rows["auto"]["controls"] if e["target"]), {})
        scores = [int(rows[m.value]["hits"] > 0) for m in MODES]
        scores.append(int(bool(page.reward and page.reward > 0 and page.terminated)))
        for idx, score in enumerate(scores):
            totals[page.task][idx] += score
        hit = " | ".join("找到" if s else "缺失" for s in scores[:-1])
        reward = f"{page.reward:g}" if page.reward is not None else "未点击"
        lines.append(
            f"| `{page.task}` | {page.seed} | `{page.target}` | "
            f"`{target.get('tag', '—')}` | `{target.get('axRole') or '—'}` | {hit} | {reward} |"
        )
    lines.append("")
    for task in CASES:
        ax, dom, auto, success = totals[task]
        n = len(SEEDS)
        lines.append(
            f"- `{task}` 找到目标的次数分别为 AX {ax}/{n}、DOM {dom}/{n}、自动 {auto}/{n}。"
            f"实际点击后，环境终止且返回正奖励 {success}/{n}。"
        )
    lines.extend(
        [
            "",
            "AX 组仍可用 DOM 和 BrowserGym 的定位信息执行动作，但只有具备受支持可访问角色的节点才能进入候选。"
            "可访问性树中的静态文字不会被自动当成链接。DOM 与自动组对带手型指针的叶子元素使用启发式判断，"
            "其他站点也可能出现可点击但没有手型指针的元素，或者只有鼠标样式而不可点击的元素。",
            "",
            "前 3 个种子对应正式 MiniWoB++ 评测，后 3 个为补充检查。本实验单独初始化环境，未读取页面的正确答案变量。"
            "截图来自本机 MiniWoB++，见[许可与署名](../../src/webpilot/web/static/previews/MiniWoB-LICENSE.txt)。",
            "",
            f"评测核心 `{experiment.core}`，网页资源 `{experiment.fixtures}`。",
            "",
            "在项目根目录运行 `.venv/bin/python scripts/target_study.py --check reports/targets` 可离线重建。"
            "安装配套 BrowserGym 和 MiniWoB++ 后，用 `.venv/bin/python scripts/target_study.py --capture my-targets --html my-targets.html` 重新采集。",
        ]
    )
    return "\n".join(lines) + "\n"


def html(experiment: Experiment) -> str:
    validate(experiment)
    data = [details(p) for p in experiment.pages]
    script = (SHOWCASE / "targets.js").read_text(encoding="utf-8")
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    logo = (ROOT / "src/webpilot/web/static/mark.svg").read_bytes()
    license_text = (ROOT / "src/webpilot/web/static/previews/MiniWoB-LICENSE.txt").read_text(
        encoding="utf-8"
    )
    fields = {
        "DIGEST": digest,
        "CSS": (SHOWCASE / "targets.css").read_text(encoding="utf-8"),
        "BRAND": "data:image/svg+xml;base64," + base64.b64encode(logo).decode(),
        "LICENSE": escape(license_text),
        "DATA": json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("<", r"\u003c"),
        "SCRIPT": script,
    }
    template = (SHOWCASE / "targets.html").read_text(encoding="utf-8")
    if set(re.findall(r"%%([A-Z]+)%%", template)) != set(fields):
        raise ValueError("感知实验模板字段不一致")
    return re.sub(r"%%([A-Z]+)%%", lambda match: fields[match[1]], template)


def save(experiment: Experiment, directory: Path) -> None:
    text = report(experiment)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "snapshots.json").write_text(
        experiment.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    (directory / "README.md").write_text(text, encoding="utf-8")


def check(directory: Path) -> Experiment:
    experiment = Experiment.model_validate_json((directory / "snapshots.json").read_bytes())
    if (directory / "README.md").read_text(encoding="utf-8") != report(experiment):
        raise ValueError("感知实验说明与原始数据不符")
    return experiment


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path, help="在真实浏览器中重新采集，使用新目录")
    mode.add_argument("--check", type=Path, help="不启动浏览器，重建候选并核对表格")
    parser.add_argument("--html", type=Path, help="在新文件中保存可离线使用的控件查看器")
    args = parser.parse_args()
    try:
        if (args.html and args.html.exists()) or (args.capture and args.capture.exists()):
            raise ValueError("输出路径已存在，请另选新位置")
        if args.capture:
            experiment = collect()
            save(experiment, args.capture)
        else:
            experiment = check(args.check)
        if args.html:
            page = html(experiment)
            args.html.parent.mkdir(parents=True, exist_ok=True)
            with args.html.open("x", encoding="utf-8") as f:
                f.write(page)
        print(f"已重建 {len(experiment.pages)} 份原始页面的三种候选列表")
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
