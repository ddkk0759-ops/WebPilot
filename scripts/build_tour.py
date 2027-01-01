"""Build a portable, guided walkthrough from the shipped real recordings.

Usage from the repository root: .venv/bin/python scripts/build_tour.py --out my-tour.html
The narrative is tied to these recordings. Refuse to narrate a mismatched run.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
from typing import Any

from PIL import Image
from reproduce import ROOT, read_report

from webpilot.models import Mode, Policy, Status, Step
from webpilot.storage import RunView

SOURCE = ROOT / "scripts" / "showcase"
DEMOS = ROOT / "docs" / "demos"
TOPICS = [
    ("color", "看图选色", "按需感知"),
    ("coupon", "跨页用券", "轨迹记忆"),
    ("booking", "满员改期", "重新规划"),
    ("recovery", "故障演练", "规则与故障注入"),
    ("results", "配对实验", "首轮实测"),
]
# Index, duration in seconds, heading, guided description. Actual actions come from the trace.
STORY = {
    "color": [
        (
            1,
            5,
            "从一句指令出发",
            "打开云岫轻量帐篷，选橙色款。把 1 件加入购物袋，再核对颜色和小计。",
        ),
        (
            2,
            5,
            "哪一个是橙色？",
            "网页只给色样编了号。分析截图像素和位置后，模型点击控件 #11，对应商品的 4 号色样。",
        ),
        (
            3,
            4,
            "读回页面反馈",
            "页面已经显示「已选橙色」。后续可直接读取结构信息，确认数量再加购。",
        ),
        (
            6,
            5,
            "核对颜色与小计",
            "核验器同时检查购物袋明细、页面回显和最终回答。6 次模型调用只传了 1 张图。",
        ),
    ],
    "coupon": [
        (
            2,
            5,
            "换了标签页，线索留下",
            "先查看会员指南。优惠码 HIKE263 和来源页一并保留，随后回到商店加购两件登山杖。",
        ),
        (
            8,
            5,
            "六步之后再用它",
            "会员指南已移出最近 5 步的窗口。规划器仍能读到优惠码摘录，并填进购物袋。",
        ),
        (
            10,
            5,
            "用应付金额验收",
            "使用优惠码后，小计 438 元，减免 60 元，应付 378 元。只填入优惠码还不够。",
        ),
    ],
    "booking": [
        (
            5,
            4,
            "首选场次提交失败",
            "用户要为两个人预约山野观星。提交周六 19:00 场次后，网页告知名额刚刚用完。",
        ),
        (
            6,
            5,
            "按用户给的备选改期",
            "页面明确拒绝了第一次预约。用户已允许满员后改约周日，模型据此调整了计划。",
        ),
        (
            8,
            4,
            "核验预约回执",
            "重规划后，页面显示模拟预约成功。核对活动名称、周日 19:00 的场次和 2 人名额。",
        ),
    ],
    "recovery": [
        (
            1,
            4,
            "模拟遮挡与点击超时",
            "规则演练在观察后临时遮挡链接。点击超时后，先重新观察订单入口。",
        ),
        (
            2,
            4,
            "链接被替换，再定位",
            "执行前主动插入新节点并替换原链接。旧编号失效，系统按语义找到了唯一候选。",
        ),
        (
            4,
            4,
            "拦下重复点击",
            "输入框已经聚焦，页面没有变化。重复点击的提议被拦截，浏览器没有再次执行。",
        ),
        (
            6,
            4,
            "拒绝没有证据的答案",
            "订单号已经填入，但尚未查询。规划器故意提前作答，核验器要求先取得物流回执。",
        ),
        (
            8,
            4,
            "恢复后再次验收",
            "第 7 步实际执行查询。最终核对订单、状态、送达日期和取件码。这次演练不计入评测。",
        ),
    ],
}


def recording(file: Path, *, allow_failure: bool = False) -> tuple[RunView, list[Step]]:
    html = file.read_text(encoding="utf-8")
    _, marker, payload = html.partition('<script type="application/json" id="record">')
    if not marker:
        raise ValueError(f"{file.name} 缺少回放数据")
    data = json.loads(payload.split("</script>", 1)[0])
    view = RunView.model_validate(data["run"])
    steps = [Step.model_validate(step) for step in data["steps"]]
    result = view.result
    if (
        not result
        or result.id != view.id
        or result.metrics != view.metrics
        or not view.status.terminal
        or (not allow_failure and result.status != Status.SUCCEEDED)
        or result.status != view.status
        or result.goal != view.request.goal
        or (
            result.status == Status.SUCCEEDED
            and (not result.check or not result.check.passed or not result.check.independent)
        )
        or [s.index for s in steps] != list(range(1, view.metrics.steps + 1))
        or sum(s.usage.tokens for s in steps) != view.metrics.usage.tokens
        or sum(s.usage.calls for s in steps) != view.metrics.usage.calls
        or sum(s.usage.images for s in steps) != view.metrics.usage.images
    ):
        raise ValueError(f"{file.name} 终态、轨迹或计量不符")
    for step in steps:
        prefix = "data:image/jpeg;base64,"
        if not step.frame or not step.frame.startswith(prefix):
            raise ValueError(f"{file.name} 第 {step.index} 步缺少截图")
        data_bytes = base64.b64decode(step.frame[len(prefix) :], validate=True)
        with Image.open(io.BytesIO(data_bytes)) as image:
            if image.format != "JPEG" or image.size != (
                step.observation.width,
                step.observation.height,
            ):
                raise ValueError(f"{file.name} 第 {step.index} 步画面尺寸不匹配")
            image.load()
    return view, steps


def verify_narrative(name: str, view: RunView, steps: list[Step]) -> None:
    expected = {"color": 6, "coupon": 10, "booking": 8, "recovery": 8}
    policy = Policy.LOCAL if name == "recovery" else Policy.MODEL
    usage = view.metrics.usage
    if (
        not view.result
        or not view.result.check
        or view.request.seed != 42
        or view.request.policy != policy
        or view.request.mode != Mode.AUTO
        or len(steps) != expected[name]
        or (policy == Policy.MODEL and usage.calls != len(steps))
    ):
        raise ValueError("所选样本与导览不符")
    evidence = " ".join(view.result.check.evidence)
    if name == "color":
        decision = steps[1].decision
        element = steps[1].observation.element(decision.action.target) if decision else None
        valid = (
            usage.images == steps[1].usage.images == 1
            and element is not None
            and decision is not None
            and str(decision.action.target) == "11"
            and element.name == "色样 4"
            and "已选橙色" in steps[2].observation.text
            and "橙色" in evidence
            and "899" in evidence
        )
    elif name == "coupon":
        ctx = steps[7].context
        valid = (
            len(steps[1].observation.tabs) == 2
            and "HIKE263" in steps[1].observation.text
            and ctx is not None
            and ctx.recent_steps == 5
            and ctx.compressed_steps == 2
            and "会员指南；优惠码 HIKE263" in ctx.text
            and all(token in evidence for token in ("438", "60", "378", "HIKE263"))
        )
    elif name == "booking":
        valid = (
            steps[4].outcome.code == "rejected"
            and steps[4].replan
            and view.metrics.replans == 1
            and "周日 19:00" in evidence
            and "2 人" in evidence
        )
    else:
        valid = (
            usage.calls == 0
            and steps[1].outcome.relocated
            and [s.outcome.code for s in steps]
            == ["action_timeout", "ok", "ok", "loop", "ok", "verification_failed", "ok", "verified"]
        )
    if not valid:
        raise ValueError(f"实际回放 {name} 与讲解文字不一致")


def scene(step: Step) -> dict[str, Any]:
    obs, decision = step.observation, step.decision
    if not decision:
        raise ValueError("这一幕缺少动作")
    action = decision.action
    target = obs.element(action.target)
    return {
        "frame": step.frame,
        "url": obs.url.removeprefix("https://"),
        "page": obs.title,
        "box": target.box.model_dump() if target and target.box and target.visible else None,
        "width": obs.width,
        "height": obs.height,
        "channels": obs.channels,
        "tool": action.tool,
        "target": action.target,
        "button": target.name if target else "",
        "value": action.value,
        "elapsed": step.elapsed_ms,
        "image": step.usage.images,
        "outcome": step.outcome.code,
        "detail": "已唯一重定位并执行" if step.outcome.relocated else step.outcome.detail,
        "ok": step.outcome.ok,
        "relocated": step.outcome.relocated,
        "compressed": step.context.compressed_steps if step.context else 0,
    }


def experiments() -> dict[str, Any]:
    """Use the archived v1 comparison for the tour, with an actual discordant pair."""
    report = read_report(ROOT / "reports" / "lab-model")
    mini = read_report(ROOT / "reports" / "miniwob-model")
    mini_metrics = {summary.mode: summary for summary in mini.summaries}
    metrics = {summary.mode: summary for summary in report.summaries}
    traces = {
        trial.mode: trial for trial in report.trials if trial.case == "compare" and trial.seed == 13
    }
    left, right = traces[Mode.FUSION], traces[Mode.AUTO]
    if (
        right.result.goal != left.result.goal
        or left.success
        or not right.success
        or left.trace[-1].tool != "stop"
        or right.trace[-1].tool != "finish"
        or any("130" not in trial.trace[-1].value for trial in (left, right))
        or mini.manifest.fingerprint != report.manifest.fingerprint
        or mini_metrics[Mode.AUTO].passed + 1 != mini_metrics[Mode.FUSION].passed
        or mini_metrics[Mode.AUTO].total != mini_metrics[Mode.FUSION].total
        or any(
            metrics[key].passed != 20 or metrics[key].total != 24
            for key in (Mode.AUTO, Mode.FUSION)
        )
        or len(
            {(row.seed, row.case) for row in report.trials if row.mode == Mode.AUTO and row.success}
            & {
                (row.seed, row.case)
                for row in report.trials
                if row.mode == Mode.FUSION and row.success
            }
        )
        != 17
    ):
        raise ValueError("首轮配对结果与讲解不一致")
    return {
        "fingerprint": report.manifest.fingerprint[:10],
        "modes": [
            {
                "key": key,
                "answer": traces[key].trace[-1].value,
                "tool": traces[key].trace[-1].tool,
                "success": traces[key].success,
                "passed": metrics[key].passed,
                "total": metrics[key].total,
                "tokens": metrics[key].mean_tokens,
                "seconds": metrics[key].mean_ms / 1000,
                "images": metrics[key].images,
                "calls": metrics[key].model_calls,
            }
            for key in (Mode.FUSION, Mode.AUTO)
        ],
    }


def assemble() -> dict[str, Any]:
    scenes: list[dict[str, Any]] = []
    chapters: list[dict[str, Any]] = []
    for key, title, focus in TOPICS:
        chapters.append({"id": key, "title": title, "focus": focus, "start": len(scenes)})
        if key == "results":
            continue
        view, steps = recording(DEMOS / (key + ".html"))
        verify_narrative(key, view, steps)
        for number, duration, headline, text in STORY[key]:
            scenes.append(
                {
                    "id": key,
                    "step": number,
                    "duration": duration,
                    "headline": headline,
                    "text": text,
                    "steps": len(steps),
                    "model": view.profile.model if view.profile else "",
                    **scene(steps[number - 1]),
                }
            )
    scenes.extend(
        [
            {
                "id": "results",
                "layout": "pair",
                "duration": 6,
                "headline": "相同的数字，不同的结果",
                "text": "两次都得到了 130 克。stop 表示放弃，只有 finish 会把回答送入独立核验。",
            },
            {
                "id": "results",
                "layout": "numbers",
                "duration": 7,
                "headline": "哪一步值得读图？",
                "text": "首轮商城对照中，两组都通过 20 项，只有 17 项共同通过。按需读图省下了部分模型输入，也改变了失败分布。",
            },
        ]
    )
    return {"scenes": scenes, "chapters": chapters, "experiment": experiments()}


def build(doc: dict[str, Any] | None = None, *, hosted: bool = False) -> str:
    if doc is None:
        doc = assemble()
    data = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
    data = data.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    brand = (ROOT / "src/webpilot/web/static/mark.svg").read_bytes()
    script = (SOURCE / "tour.js").read_text(encoding="utf-8")
    css = (SOURCE / "tour.css").read_text(encoding="utf-8")
    template = (SOURCE / "tour.html").read_text(encoding="utf-8")
    # Resolve the caption before calculating the script hash for the page's CSP.
    script = script.replace("{{EDITION}}", "交互导览" if hosted else "离线导览")
    meta = links = ""
    if hosted:
        meta = """
  <meta name="description" content="跟随 80 秒浏览器回放，看 WebPilot 如何选颜色、跨页用券、处理预约满员并核实结果。">
  <meta property="og:type" content="website">
  <meta property="og:title" content="WebPilot · 多模态浏览器智能体">
  <meta property="og:description" content="80 秒交互导览，含真实 Chromium 任务回放和模拟商城对照实验。">
  <meta property="og:image" content="https://raw.githubusercontent.com/ddkk0759-ops/WebPilot/main/docs/screenshots/workbench.png">
  <meta property="og:image:alt" content="WebPilot 工作台与浏览器预览">"""
        links = """
      <a href="https://github.com/ddkk0759-ops/WebPilot">GitHub 源码 <span aria-hidden="true">↗</span></a>
      <a href="WebPilot-demo.zip" download>下载离线演示 <span aria-hidden="true">↓</span></a>"""
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    return (
        template.replace("{{SCRIPT_DIGEST}}", digest)
        .replace("{{SITE_META}}", meta)
        .replace("{{SITE_LINKS}}", links)
        .replace("{{BRAND}}", "data:image/svg+xml;base64," + base64.b64encode(brand).decode())
        .replace("{{CSS}}", css)
        .replace("{{SCRIPT}}", script)
        .replace("{{DATA}}", data)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="输出 HTML 文件")
    args = parser.parse_args()
    try:
        document = build()
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as file:
            file.write(document)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print("已校验 4 份真实回放和 2 份初始模型报告，并导出导览", args.out.resolve())


if __name__ == "__main__":
    main()
