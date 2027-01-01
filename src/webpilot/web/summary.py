"""A static projection of a completed run with no free text from the trace."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from webpilot.models import Status, Step, Tool
from webpilot.storage import RunView

# Every label comes from this module. Never splice user / browser / planner text,
# IDs, file names, raw error codes, model names or dates into the document.
_STATUS = {
    Status.SUCCEEDED: "验证通过",
    Status.FAILED: "未完成",
    Status.UNVERIFIED: "未独立核验",
    Status.CANCELLED: "已取消",
    Status.TIMEOUT: "已超时",
}
_TOOLS = {
    Tool.CLICK: "点击",
    Tool.HOVER: "悬停",
    Tool.FILL: "填写",
    Tool.SELECT: "选择",
    Tool.CHECK: "勾选",
    Tool.PRESS: "按键",
    Tool.SCROLL: "滚动",
    Tool.WAIT: "等待",
    Tool.BACK: "后退",
    Tool.TAB: "切换标签",
    Tool.INSPECT: "查看截图",
    Tool.FINISH: "作答",
    Tool.STOP: "停止",
}
_EFFECTS = {
    "confirmed": "写入已确认",
    "unknown": "提交待核对",
    "rejected": "提交被拒绝",
    "prevented": "已拦截",
    "not_sent": "未发出",
}


@lru_cache(maxsize=1)
def _styles() -> str:
    return Path(__file__).with_name("static").joinpath("summary.css").read_text(encoding="utf-8")


def _number(n: int) -> str:
    # Counters alone may cross this boundary, never arbitrary values or booleans.
    if type(n) is not int or n < 0:
        raise ValueError("统计记录中出现无效计数")
    return f"{n:,}"


def _source(step: Step) -> str:
    d = step.decision
    if d and d.receipt_answer:
        return "本机整理"
    if d and d.reused:
        return "复用导航"
    if d and d.evidence_stop:
        return "本机复核"
    if step.usage.calls:
        return "模型"
    return "本机"


def _outcome(step: Step) -> str:
    if step.outcome.effect:
        return _EFFECTS[step.outcome.effect.status]
    if step.outcome.code == "stopped":
        return "停止"
    if step.outcome.ok:
        return "通过" if step.check and step.check.passed else "已执行"
    return "重新规划" if step.replan else "未通过"


def _row(step: Step) -> str:
    tool = _TOOLS[step.decision.action.tool] if step.decision else "未决策"
    style = "ok" if step.outcome.ok else "warn"
    return (
        f'<tr><th scope="row">{_number(step.index)}</th><td>{tool}</td>'
        f'<td>{_source(step)}</td><td class="{style}">{_outcome(step)}</td>'
        f"<td>{_number(step.usage.tokens)}</td></tr>"
    )


def _account(view: RunView) -> str:
    result = view.result
    if not result:
        raise ValueError("任务尚未结束")
    check = result.check
    audit = check.assessment if check else None
    if result.write_review:
        return "有一次提交尚未核实。请回到原工作台核对，避免重复提交。"
    if audit and audit.stop_reason:
        return "页面显示条件不满足，任务已停止。未记录业务写入。"
    if audit and audit.effects is not None:
        return f"业务写入 {_number(audit.commits)} 次，重复提交 {_number(audit.repeated)} 次。"
    if result.engine == "browsergym":
        return "任务结果按评测环境返回的奖励判定。"
    return "缺少完整的业务写入核验记录。"


def summary_html(view: RunView, steps: list[Step]) -> bytes:
    """Use only counters, booleans and enumerated categories. No script or remote assets."""
    result = view.result
    m = view.metrics
    u = m.usage
    if (
        not result
        or view.status not in _STATUS
        or result.status != view.status
        or result.metrics != m
        or m.steps != len(steps)
        or [step.index for step in steps] != list(range(1, len(steps) + 1))
    ):
        raise ValueError("任务统计与已保存步骤不一致")
    passed = (
        view.status == Status.SUCCEEDED
        and result.check
        and result.check.passed
        and result.check.independent
    )
    if view.status == Status.SUCCEEDED and not passed:
        raise ValueError("缺少独立核验记录")
    status = _STATUS[view.status]
    if result.write_review:
        status = "提交待核对"
    elif result.check and result.check.assessment and result.check.assessment.stop_reason:
        status = "条件不满足，已停止"
    tone = "ok" if passed else "warn"
    if type(m.elapsed_ms) is not int or m.elapsed_ms < 0:
        raise ValueError("统计记录中出现无效耗时")
    duration = f"{m.elapsed_ms / 1000:,.1f}"
    total_label = "Token（含估计）" if u.estimated else "Token"
    details = [
        ("浏览器操作", m.actions),
        ("重规划", m.replans),
        ("图片输入", u.images),
        ("本机整理答案", m.receipt_answers),
    ]
    counters = "".join(f"<li>{label} <b>{_number(value)}</b></li>" for label, value in details)
    timeline = (
        '<table><thead><tr><th scope="col">步骤</th><th scope="col">操作</th>'
        '<th scope="col">决策</th><th scope="col">结果</th><th scope="col">Token</th>'
        "</tr></thead><tbody>" + "".join(map(_row, steps)) + "</tbody></table>"
        if steps
        else '<p class="empty">没有已保存的步骤。</p>'
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>WebPilot · 统计摘要</title>
<style>{_styles()}</style>
</head>
<body>
<main>
<header><strong><i aria-hidden="true"></i>WebPilot</strong><span>离线文件</span></header>
<section aria-labelledby="summary">
<div class="heading"><h1 id="summary">统计摘要</h1><b class="status {tone}">{status}</b></div>
<p>{_account(view)}</p>
<dl>
<div><dt>已记录步骤</dt><dd>{_number(m.steps)}</dd></div>
<div><dt>模型调用</dt><dd>{_number(u.calls)}</dd></div>
<div><dt>{total_label}</dt><dd>{_number(u.tokens)}</dd></div>
<div><dt>运行时间（秒）</dt><dd>{duration}</dd></div>
</dl>
<ul>{counters}</ul>
</section>
<section aria-labelledby="timeline">
<h2 id="timeline">逐步统计</h2>
{timeline}
<p class="fine">任务中断时，总用量可能包含尚未写入步骤的模型调用。</p>
</section>
<footer>只保留操作类别、结果和用量。不含指令、答案、页面内容、截图、模型名称或任务编号。操作顺序和用量仍可能体现工作习惯，请在转发前核对。</footer>
</main>
</body></html>""".encode()
