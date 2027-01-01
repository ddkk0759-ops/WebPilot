"""Rebuild the published index, offline report and answer audits without inference.

Only the named benchmark directories participate. Extra workbench data and local
experiments are never exported. The default mode checks files without writing.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import audit_answers
import compare
import grounding
import verification_view
from reproduce import ROOT, prepared_source, read_report, verify_archived_lab, verify_source

from webpilot.eval.report import Report
from webpilot.models import Mode, Policy
from webpilot.web.replay import REPORT_NAME, report_html

CATALOG = (
    "lab-model",
    "lab-optimized",
    "miniwob-model",
    "miniwob-optimized",
    "lab-local",
    "miniwob-local",
    "lab-holdout",
)
REPORTS = ROOT / "reports"
RECEIPTS = REPORTS / "verification"


def collect(names: list[str]) -> dict[str, Report]:
    if not names or len(set(names)) != len(names):
        raise ValueError("报告列表为空或包含重复项")
    seen: set[str] = set()
    result = {}
    for name in names:
        if not re.fullmatch(REPORT_NAME, name) or (REPORTS / name).is_symlink():
            raise ValueError(f"报告目录无效 {name}")
        directory = REPORTS / name
        report = read_report(directory)
        if (directory / "README.md").read_text(encoding="utf-8") != report.markdown():
            raise ValueError(f"逐任务表格与归档不一致 {name}")
        ids = {row.result.id for row in report.trials}
        if seen.intersection(ids):
            raise ValueError(f"报告重复使用其他实验的运行编号 {name}")
        seen.update(ids)
        result[name] = report
    return result


def audit_versions(archive: dict[str, Report], files: list[Path]) -> list[dict[str, Any]]:
    """Run the very same response probes against each distinct archived evaluator."""
    labs = {key: r for key, r in archive.items() if r.manifest.experiment.suite == "lab"}
    receipts = audit_answers.load(files)
    expected = {(trial.case, trial.seed) for r in labs.values() for trial in r.trials}
    if set(receipts) != expected:
        raise ValueError("商城任务、种子和参考回执未一一匹配")
    versions = dict.fromkeys(
        r.manifest.fingerprint for r in sorted(archive.values(), key=lambda r: r.finished_at)
    )
    proofs = []
    for version in versions:
        with prepared_source(version) as source:
            verify_archived_lab(source)
            env = verify_source(version, source)
            output = subprocess.check_output(
                [
                    sys.executable,
                    str(ROOT / "scripts/audit_answers.py"),
                    "--receipts",
                    *map(str, files),
                    "--reports",
                    *(str(REPORTS / key) for key in labs),
                ],
                env=env,
                cwd=ROOT,
            )
        proof = json.loads(output)
        if not proof["controls"] or proof["verifier"] != version:
            raise ValueError("核验器版本错误或没有对照题")
        proofs.append(proof)

    def inputs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{k: v for k, v in row.items() if k != "accepted"} for row in rows]

    for proof in proofs[1:]:
        for section in ("controls", "checked"):
            if inputs(proof[section]) != inputs(proofs[0][section]):
                raise ValueError("核验器收到的对照题或历史回答不一致")
    return proofs


def index(archive: dict[str, Report], proofs: list[dict[str, Any]], files: list[Path]) -> str:
    aliases = {proof["verifier"]: f"V{i}" for i, proof in enumerate(proofs, 1)}
    trials = [trial for report in archive.values() for trial in report.trials]
    counts = Counter(
        report.manifest.experiment.policy for report in archive.values() for _ in report.trials
    )
    calls = sum(t.result.metrics.usage.calls for t in trials)
    tokens = sum(t.result.metrics.usage.tokens for t in trials)
    estimation = "，含估算" if any(t.result.metrics.usage.estimated for t in trials) else ""
    lines = [
        "# WebPilot 实验档案",
        "",
        "| 想复核的问题 | 记录与评测方法 |",
        "| --- | --- |",
        "| V11 · 标题已点过，真的看到了链接吗？ | [24 对新案例的模型结果](panels-v11/README.md) · [预登记方案](panels-v11/protocol.md) · [研究笔记](../output/research-2026/panel-navigation.md) |",
        "| V10 · 已知筛选条件时，还要调用模型吗？ | [432 次本机查询与 96 次补问](table-v10/README.md) · [可下载的班车表](../examples/shuttle.csv) |",
        "| V9 · 工种不同，为什么会抄到相邻行？ | [24 张表的模型对照](multikey-v9/README.md) · [研究笔记](../output/research-2026/conditional-lookup.md) |",
        "| V8 · 提交前表单变了怎么办？ | [三版对照和原始事件](changes-v8/README.md) · [单步与后续计分](changes-v8/protocol.md) · [研究笔记](../output/research-2026/form-changes.md) |",
        "| V7 · 填对两个框后为什么还会失败？ | [两项 MiniWoB++ 任务](forms-v7/README.md) · [预登记方案](forms-v7/protocol.md) · [复查第 4 步](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/labels/4) |",
        "| V6 · 没有控件时，模型能找对行列吗？ | [同页换行的真实模型对照](grid-v6/README.md) · [预先固定的计分规则](grid-v6/protocol.md) · [逐题演示](https://ddkk0759-ops.github.io/WebPilot/grid.html) |",
        "| V6 · 页面上出现了答案，为什么仍会答错？ | [按行列核验的 72 个固定回答](field-v6/README.md) · [亲手交换两行](https://ddkk0759-ops.github.io/WebPilot/field.html) |",
        "| V6 · 两个条件同时满足了吗？ | [多条件核验的 112 个案例](matching-v6/README.md) · [补充乘车方向](https://ddkk0759-ops.github.io/WebPilot/field.html#repeat) |",
        "| V5 · 计划、用量和新页面 | [回执整理](../docs/comparisons/receipts.md) · [句尾和缺失条件](fragments-v5/README.md) · [地点迁移](transfer-v5/README.md) · [单项原文](lookup-v5/README.md) |",
        "| V4 · 任务中途出了意外 | [写入、权限、记忆与成本](../docs/reliability.md) · [交互实验](https://ddkk0759-ops.github.io/WebPilot/reliability.html) |",
        "",
        "同一题在不同版本或不同条件下会运行多次。各报告分别列出真实模型调用、规则执行或预设回答的范围，请按每项实验的分母理解结果。",
        "",
        "## V1 至 V3",
        "",
        "[交互报告](../docs/report.html)　·　[实验方法与结论](../docs/experiments.md)　·　[逐对差值](../docs/comparisons/paired.csv)　·　[跨页记忆](memory/README.md)　·　[故障恢复](recovery/README.md)",
        "",
        f"下列 {len(archive)} 份历史报告共有 {len(trials):,} 个互不重复的运行编号。"
        f"其中模型策略 {counts[Policy.MODEL]} 次，规则策略 {counts[Policy.LOCAL]} 次。"
        f"记录了 {calls:,} 次模型调用和 {tokens:,} 个输入与输出 Token{estimation}。"
        "额外的演示、试运行、参考回执、故障注入和记忆实验均不在这些数字内。不同任务集的成功率分开报告。",
        "",
        "## 全部运行",
        "",
        "每个目录的报告保留了所有感知方式。下表的通过数和均值仅取自动切换组，包含失败任务。"
        "点击报告名查看其他模式，点击轨迹文件查看逐步反馈。",
        "",
        "| 报告 | 版本 | 种子 | 运行总数 | 自动通过 | 平均步数 | 平均秒数 | 平均 Token | 明细 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for key, report in archive.items():
        auto = next((s for s in report.summaries if s.mode == Mode.AUTO), None)
        if not auto:
            raise ValueError(f"正式报告缺少自动切换组 {key}")
        seeds = "、".join(map(str, report.manifest.experiment.seeds))
        lines.append(
            f"| [{key}]({key}/README.md) | {aliases[report.manifest.fingerprint]} | {seeds} | "
            f"{len(report.trials)} | {auto.passed}/{auto.total} | {auto.mean_steps:.2f} | "
            f"{auto.mean_ms / 1000:.2f} | {auto.mean_tokens:,.1f} | [CSV]({key}/runs.csv) · "
            f"[轨迹]({key}/trials.jsonl) |"
        )
    lines.extend(
        [
            "",
            "## 商城回答复查",
            "",
            "[交互对照](../docs/verification.html)可以逐条查看回答的文字变化、预期判定和各版结果。",
            "",
            "用规则策略在全新 Chromium 会话中重新完成相同种子的任务，"
            "记录最终可见文本、路径、访问记录和商城状态。固定这些已成功的参考状态，只替换回答。"
            "每个版本的核验器都收到相同的回答和回执。MiniWoB++ 用环境奖励验收，没有加入这项复查。",
            "",
            "正例和反例由开发者编写，用于回归测试。每个模板只在第一个种子上计一次。"
            "反例涉及金额、否定、矛盾表述、场次、人数、颜色、净重、订单号等。"
            "这组题用于修订规则，不能估计真实误判率。",
            "",
            "| 核验器与明细 | 评测核心指纹 | 正例接受 | 反例误放行 | 已通过的历史回答仍被接受 |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
    )
    for proof in proofs:
        label = aliases[proof["verifier"]]
        yes = [r for r in proof["controls"] if r["expected"]]
        no = [r for r in proof["controls"] if not r["expected"]]
        checked = proof["checked"]
        lines.append(
            f"| [{label}](verification/{label.lower()}.json) | `{proof['verifier'][:12]}` | "
            f"{sum(r['accepted'] for r in yes)}/{len(yes)} | "
            f"{sum(r['accepted'] for r in no)}/{len(no)} | "
            f"{sum(r['accepted'] for r in checked)}/{len(checked)} |"
        )
    lines.extend(
        [
            "",
            "历史回答来自上表全部商城报告中当时独立验收通过的记录。复查只能说明回答与参考状态是否相符。"
            "当时有没有实际操作、为何终止，仍以原始轨迹和当时的验收为准。这里不更改任何正式成绩。"
            "核验器支持有限的中文表达，可能拒绝正确的改写或遗漏未覆盖的矛盾。",
            "",
            "参考回执见 " + "、".join(f"[{p.name}](verification/{p.name})" for p in files) + "。",
            "",
            "## 离线校验",
            "",
            "在项目根目录运行 `.venv/bin/python scripts/check_evidence.py`。"
            "脚本会对照报告、CSV、JSONL 和离线 HTML，核对每版评测核心的源码指纹，"
            "再重做表中的回答复查。需要 Python 项目依赖和 Git，不调用模型或启动浏览器。"
            "校验检查的是本地文件的一致性，无法独立证明文件的来源。",
            "",
        ]
    )
    return "\n".join(lines)


def generate(archive: dict[str, Report], files: list[Path]) -> dict[str, bytes]:
    proofs = audit_versions(archive, files)
    return {
        **comparisons(archive),
        "docs/report.html": report_html(archive),
        "docs/verification.html": verification_view.build(proofs, files),
        "reports/README.md": index(archive, proofs, files).encode(),
        **{
            f"reports/verification/v{i}.json": (
                json.dumps(proof, indent=2, ensure_ascii=False) + "\n"
            ).encode()
            for i, proof in enumerate(proofs, 1)
        },
    }


def comparisons(archive: dict[str, Report]) -> dict[str, bytes]:
    """Regenerate the published same-version and cross-version paired analyses."""
    comparisons = {
        "lab-routing": ("lab-model", "lab-model"),
        "mini-routing": ("miniwob-model", "miniwob-model"),
        "lab-optimized-routing": ("lab-optimized", "lab-optimized"),
        "mini-optimized-routing": ("miniwob-optimized", "miniwob-optimized"),
        "lab-version": ("lab-model", "lab-optimized"),
        "mini-version": ("miniwob-model", "miniwob-optimized"),
        "lab-holdout-routing": ("lab-holdout", "lab-holdout"),
    }
    outputs = {}
    pairs = []
    for filename, (a, b) in comparisons.items():
        if a not in archive or b not in archive:
            continue
        start = Mode.FUSION if a == b else Mode.AUTO
        if start not in archive[a].manifest.experiment.modes:
            continue
        before = compare.Group.read(REPORTS / a, start)
        after = compare.Group.read(REPORTS / b, Mode.AUTO)
        outputs[f"docs/comparisons/{filename}.md"] = compare.render(before, after).encode()
        pairs.append((before, after))
    outputs["docs/comparisons/paired.csv"] = compare.pairs_csv(pairs).encode("utf-8-sig")
    labs = [
        REPORTS / k
        for k, r in archive.items()
        if r.manifest.experiment.suite == "lab"
        and set(grounding.TARGETS).intersection(r.manifest.experiment.cases)
    ]
    if labs:
        outputs["docs/comparisons/grounding.md"] = grounding.render(labs).encode()
    return outputs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, help="预览生成结果，写入一个新目录")
    parser.add_argument("--reports", nargs="+", help="仅预览时可指定已归档的目录名")
    args = parser.parse_args()
    if args.reports and not args.stage:
        parser.error("校验时必须包含全部正式报告")
    if args.stage and args.stage.exists():
        parser.error("预览目录已存在")
    try:
        archive = collect(args.reports or list(CATALOG))
        files = [RECEIPTS / "reference.jsonl"]
        if "lab-holdout" in archive:
            files.append(RECEIPTS / "fresh.jsonl")
        outputs = generate(archive, files)
        if args.stage:
            args.stage.mkdir(parents=True)
        for name, payload in outputs.items():
            if args.stage:
                dest = args.stage / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as stream:
                    stream.write(payload)
            elif (ROOT / name).read_bytes() != payload:
                raise ValueError(f"已归档文件与重算结果不同 {name}")
        total = sum(len(r.trials) for r in archive.values())
        print("已生成预览" if args.stage else "校验通过", f"{len(archive)} 份报告，{total} 次运行")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
