"""Recompute the offline reliability studies and check links between paired groups."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import compare
import field_report as report
import interruption_demo
import reproduce

from webpilot.eval.miniwob import FIXTURE_SHA256
from webpilot.eval.report import Trial
from webpilot.models import Mode, Policy, Tool
from webpilot.web.replay import offline_html
from webpilot.web.trace import read_trace

BASE = report.REPORTS
DOCS = report.ROOT / "docs"
EXPERIMENTS = {
    "lab-v3-control": reproduce.V3,
    "lab-v4-auto": reproduce.V4_FINAL,
    "lab-v4-navigation": reproduce.V4_FINAL,
    "miniwob-v3-control": reproduce.V3,
    "miniwob-v4-auto": reproduce.V4_FINAL,
    "miniwob-v4-fields": reproduce.V4_FIELDS,
}
LAB = ("lab-v3-control", "lab-v4-auto", "lab-v4-navigation")
MINI = ("miniwob-v3-control", "miniwob-v4-auto", "miniwob-v4-fields")


def check_navigation(trial: Trial, enabled: bool) -> None:
    positions = [i for i, step in enumerate(trial.trace) if step.reused]
    if len(positions) != trial.result.metrics.navigation_reuses or len(positions) > int(enabled):
        raise ValueError("复用次数与操作记录或任务配置不符")
    for i in positions:
        prior = trial.trace[i - 1].effect if i else None
        step = trial.trace[i]
        if (
            not prior
            or prior.operation != "bag_add"
            or prior.interruption
            or prior.status != "confirmed"
            or step.effect is not None
            or step.tokens
            or step.tool != "click"
            or "购物袋" not in step.element
        ):
            raise ValueError("缺少可复用的加购回执，或复用了不允许的动作")


def comparison_files() -> dict[Path, bytes]:
    """Rebuild only from the matched case, seed, prompt and budget."""
    sources = [compare.Group.read(BASE / name, Mode.AUTO) for name in LAB]
    files = {}
    pairs = [
        (sources[0], sources[1], "v4-upgrade"),
        (sources[1], sources[2], "v4-navigation"),
    ]
    old, new, revised = [compare.Group.read(BASE / name, Mode.AUTO) for name in MINI]
    pairs.append((old, new, "v4-miniwob"))
    pairs.append((new, revised, "v4-miniwob-fields"))
    for first, second, name in pairs:
        compare.validate_pair(first, second)
        if first.report.manifest.runtime != second.report.manifest.runtime:
            raise ValueError(f"模型参数、环境或依赖版本不同 {name}")
        target = DOCS / "comparisons" / name
        files[target.with_suffix(".md")] = compare.render(first, second, None).encode()
        files[target.with_suffix(".csv")] = compare.pairs_csv([(first, second)]).encode("utf-8-sig")
    return files


def verify_benchmarks() -> None:
    ids: set[str] = set()
    for name, source in EXPERIMENTS.items():
        suite = "lab" if name in LAB else "miniwob"
        enabled = name == "lab-v4-navigation"
        data = reproduce.read_report(BASE / name)
        plan = data.manifest.experiment
        if (
            data.manifest.fingerprint != source
            or plan.suite != suite
            or plan.policy != Policy.MODEL
            or plan.modes != (Mode.AUTO,)
            or plan.reuse_navigation != enabled
            or data.manifest.runtime["model"] != "qwen3-vl-4b"
            or data.manifest.runtime["backend"] != "local"
        ):
            raise ValueError(f"版本、模型或任务配置不一致 {name}")
        seeds = (1201, 1202, 1203, 1204, 1205) if suite == "lab" else (7307, 7313, 7321, 7331, 7333)
        if len(data.trials) != 40 or plan.seeds != seeds:
            raise ValueError(f"任务网格不一致 {name}")
        if suite == "miniwob" and data.manifest.runtime.get("miniwob_sha256") != FIXTURE_SHA256:
            raise ValueError("MiniWoB++ 页面与固定版本不符")
        for trial in data.trials:
            if trial.result.id in ids:
                raise ValueError(f"重复的运行编号 {name}")
            ids.add(trial.result.id)
            check_navigation(trial, enabled)
            if suite == "miniwob":
                check = trial.result.check
                if trial.result.engine != "browsergym" or (
                    trial.success
                    and (
                        not check
                        or f"seed={trial.seed}" not in check.evidence
                        or "reward=1" not in check.evidence
                        or f"browsergym/miniwob.{trial.case}" not in check.evidence
                    )
                ):
                    raise ValueError("缺少对应环境的实际奖励")
            if suite == "lab" and source == reproduce.V4_FINAL and trial.success:
                check = trial.result.check
                a = check.assessment if check else None
                if not a or not (a.state and a.order and a.effects and a.answer):
                    raise ValueError("成功任务没有同时满足四项核验")
        print(f"{name} · {len(data.trials)} 条 · {source[:12]}", flush=True)
    for expected in set(EXPERIMENTS.values()):
        with reproduce.prepared_source(expected) as src:
            reproduce.verify_source(expected, src)


def library_protocols() -> None:
    for policy in ("probe", "model"):
        items = []
        groups = {
            f"v3-{policy}": reproduce.V3,
            f"v4-{policy}": reproduce.V4 if policy == "probe" else reproduce.V4_FINAL,
        }
        if policy == "model":
            groups["v4-rows"] = reproduce.V4_ROWS
        for group, expected in groups.items():
            folder = BASE / f"reveal-{group}"
            plan = report.load(folder / "protocol.json")
            code = plan.pop("code")
            if code != expected or plan["policy"] != policy:
                raise ValueError(f"图书馆代码或策略不符 {folder.name}")
            rows = report.load(folder / "scores.json")
            keys = [r["key"] for r in rows]
            if len(keys) != 36 or len(set(keys)) != len(keys):
                raise ValueError("图书馆样本不完整")
            items.append((plan, keys))
        if any(item != items[0] for item in items[1:]):
            raise ValueError("图书馆各版的任务、顺序、模型或环境不匹配")


def offline(script: str, *args: str) -> None:
    print(f"核对 {script} {' '.join(args)}", flush=True)
    subprocess.run(
        [sys.executable, f"scripts/{script}.py", *args],
        cwd=report.ROOT,
        check=True,
    )


def check_coupon_replay() -> None:
    """The sample is a separate recording, outside the paired benchmark grid."""
    source = DOCS / "examples/coupon-v4.zip"
    view, steps = read_trace(source)
    check = view.result.check if view.result else None
    audit = check.assessment if check else None
    if (
        view.request.scenario != "coupon"
        or view.request.seed != 8723
        or not view.request.reuse_navigation
        or view.request.policy != Policy.MODEL
        or not view.profile
        or not view.profile.local
        or view.profile.response_format != "json_schema"
        or not check
        or not check.passed
        or not audit
        or audit.commits != 2
        or audit.repeated
        or view.metrics.usage.calls != 8
        or len(steps) != 9
        or [s.index for s in steps if s.decision and s.decision.reused] != [6]
        or not steps[-1].context
        or not any(s.step == 2 and s.quote == "优惠码 HIKE772" for s in steps[-1].context.sources)
        or source.with_suffix(".html").read_bytes() != offline_html(view, steps)
    ):
        raise ValueError("演示用券轨迹、引用或离线回放有差异")


def check_subtotal_replay() -> None:
    """Separate development replay, never counted as a change to the four-arm study."""
    path = DOCS / "examples/subtotal-v4.zip"
    view, steps = read_trace(path)
    check = view.result.check if view.result else None
    audit = check.assessment if check else None
    if (
        view.request.scenario != "backpack"
        or view.request.seed != 1277
        or not view.request.reuse_navigation
        or not view.profile
        or not view.profile.local
        or view.profile.response_format != "json_object"
        or not check
        or not check.passed
        or not audit
        or audit.commits != 1
        or audit.repeated
        or len(steps) != 6
        or view.metrics.usage.calls != 5
        or [s.index for s in steps if s.decision and s.decision.reused] != [5]
        or not steps[-1].context
        or "同时回答商品名称" not in steps[-1].context.text
        or not view.result
        or "小计：¥738" not in view.result.answer
        or "砾石徒步包" not in view.result.answer
        or path.with_suffix(".html").read_bytes() != offline_html(view, steps)
    ):
        raise ValueError("背包小计的独立复测与回放不一致")


def check_stop_replay() -> None:
    """This example reruns one request. The 54 prefix replays do not call the model."""
    source = DOCS / "examples/stop-v4.zip"
    view, steps = read_trace(source)
    check = view.result.check if view.result else None
    audit = check.assessment if check else None
    goal = next(
        row["trial"]["result"]["goal"]
        for row in report.records(BASE / "constraints-v4-model/records.jsonl")
        if row["cell"] == {"task": "cheapest", "seed": 4211, "arm": "blocked"}
    )
    if (
        not view.request.stop_on_evidence
        or view.request.seed != 4211
        or view.request.goal != goal
        or view.request.policy != Policy.MODEL
        or not view.profile
        or not view.profile.local
        or view.profile.model != "qwen3-vl-4b"
        or not check
        or check.passed
        or not audit
        or not audit.stop_reason
        or audit.commits
        or len(steps) != 2
        or not steps[0].decision
        or steps[0].decision.action.tool != Tool.CLICK
        or not steps[1].decision
        or not steps[1].decision.evidence_stop
        or steps[1].decision.action.tool != Tool.STOP
        or "319 元" not in steps[1].decision.action.value
        or [s.usage.calls for s in steps] != [1, 0]
        or view.metrics.usage.calls != 1
        or source.with_suffix(".html").read_bytes() != offline_html(view, steps)
    ):
        raise ValueError("模型提前停止示例与指令、页面证据或回放不符")


def check_hover_replay() -> None:
    view, steps = read_trace(BASE / "reveal-v4-model/hover-3061-632.zip")
    actions = [s.decision.action for s in steps if s.decision]
    if (
        not view.result
        or not view.result.check
        or not view.result.check.passed
        or [a.tool for a in actions] != [Tool.HOVER, Tool.CLICK, Tool.CLICK, Tool.FINISH]
        or actions[0].target != 1
        or actions[1].target != 1
        or (DOCS / "examples/hover-v4.html").read_bytes() != offline_html(view, steps)
    ):
        raise ValueError("悬停任务回放与实验轨迹不同")


def verify_decisions() -> None:
    """Check the counterbalanced runs against the pinned consent build."""
    if report.load(BASE / "decision-v4/protocol.json")["source"] != reproduce.V4_CONSENT:
        raise ValueError("决策格式对照版本不一致")
    checkpoint = (BASE / "decision-v4/checkpoint.json").is_file()
    offline(
        "decision_checkpoint" if checkpoint else "decision_study", "--check", "reports/decision-v4"
    )


def verify_studies() -> None:
    """Read frozen study outputs without creating new observations or model calls."""
    # Historical decision-study workers import the navigation checks from this
    # module using archived engines that predate approvals and summary exports.
    import confirmation_demo
    import delivery_demo

    from webpilot.web.summary import summary_html

    official = {
        "constraints-v4-local": reproduce.V4,
        "constraints-v4-model": reproduce.V4_FINAL,
        "receipts-v4": reproduce.V4_FINAL,
        "recall-v4": reproduce.V4_FINAL,
        "fields-v4": reproduce.V4_FIELDS,
        "fields-v4-guidance": reproduce.V4_GUIDANCE,
    }
    for name, source in official.items():
        if report.load(BASE / name / "settings.json")["source"] != source:
            raise ValueError(f"非对应版本 {name}")
    if report.load(BASE / "claims-v4/regression.json")["source"] != reproduce.V4_FINAL:
        raise ValueError("回答回归版本不一致")
    if report.load(BASE / "observe-v4/summary.json")["candidate"] != reproduce.V4_FINAL:
        raise ValueError("页面观察版本不一致")
    if report.load(BASE / "rows-v4/protocol.json")["source"] != reproduce.V4_ROWS:
        raise ValueError("同名入口对照版本不一致")
    if report.load(BASE / "reveal-v4-guard/protocol.json")["source"] != reproduce.V4_GUARD:
        raise ValueError("同名入口端到端复测版本不一致")
    if report.load(BASE / "reveal-v4-guidance/protocol.json")["source"] != reproduce.V4_GUIDANCE:
        raise ValueError("作答提示复测版本不一致")
    transfer = report.load(BASE / "reveal-v4-transfer/protocol.json")
    if (
        transfer["code"] != reproduce.V4_ANSWER
        or transfer["seeds"] != [3209, 3251]
        or transfer["policy"] != "model"
    ):
        raise ValueError("新种子的书目实验配置不一致")
    original_rows = report.load(BASE / "rows-v4/protocol.json")
    for variant, version in (
        ("answer", reproduce.V4_ANSWER),
        ("format", reproduce.V4_FORMAT),
        ("direct", reproduce.V4_DIRECT),
    ):
        rows = report.load(BASE / f"rows-v4-{variant}/protocol.json")
        library = report.load(BASE / f"reveal-v4-{variant}/protocol.json")
        if rows != {**original_rows, "source": version} or library["source"] != version:
            raise ValueError(f"条件答复复测场景、推理配置或程序版本不一致 {variant}")
        offline("row_guard_study", "--check", f"reports/reveal-v4-{variant}")
        offline("row_study", "--check", f"reports/rows-v4-{variant}")
    if report.load(BASE / "stop-replay-v4/protocol.json")["source"] != reproduce.V4_STOPS:
        raise ValueError("提前停止重放版本不一致")
    with reproduce.prepared_source(reproduce.V4_STOPS) as src:
        reproduce.verify_source(reproduce.V4_STOPS, src)
    library_protocols()
    check_coupon_replay()
    check_subtotal_replay()
    check_stop_replay()
    check_hover_replay()
    confirmation = DOCS / "examples/confirm-v5.zip"
    delivery = DOCS / "examples/status-v5.zip"
    if delivery.with_suffix(".html").read_bytes() != delivery_demo.page(delivery):
        raise ValueError("限字段物流回放与实际步骤不一致")
    if confirmation.with_suffix(".html").read_bytes() != confirmation_demo.page(confirmation):
        raise ValueError("预约逐次确认的回放与原始轨迹不一致")
    if (DOCS / "summary.html").read_bytes() != summary_html(*read_trace(confirmation)):
        raise ValueError("统计摘要与预约逐次确认轨迹不一致")
    cut = DOCS / "examples/interrupted-v4.zip"
    if cut.with_suffix(".html").read_bytes() != interruption_demo.page(cut):
        raise ValueError("服务中断回放与原始轨迹不一致")
    for group, script, old, new in (
        ("permission-v4", "permission_study", reproduce.V4_FINAL, reproduce.V4_PERMISSIONS),
        ("consent-v4", "consent_study", reproduce.V4_PERMISSIONS, reproduce.V4_CONSENT),
        ("intent-v5", "intent_pairs", reproduce.V5_LOOKUP, reproduce.V5_REQUESTS),
        ("fragments-v5", "fragment_study", reproduce.V5_RECEIPT, reproduce.V5_FRAGMENTS),
    ):
        versions = []
        for name, source in zip(report.permission_folders(group), (old, new), strict=True):
            saved = report.load(BASE / name / "summary.json")
            if saved["source"] != source:
                raise ValueError("指令实验版本不一致")
            versions.append((saved["runner"], saved["chromium"]))
            offline(script, "--check", "reports/" + name)
        if versions[0] != versions[1]:
            raise ValueError("指令实验脚本或浏览器不一致")
        report.permission_data(BASE, group)
    offline("write_results", "--out", "reports/write-study", "--check")
    for split in ("development", "transfer"):
        offline("claims_review", "--split", split, "--check")
    offline("review_changes", "--check")
    for name, script in (
        ("receipts-v4", "receipt_study"),
        ("recall-v4", "recall_study"),
        ("fields-v4", "field_state_study"),
        ("fields-v4-guidance", "field_guidance_study"),
        ("constraints-v4-local", "constraint_study"),
        ("constraints-v4-model", "constraint_study"),
        ("stop-replay-v4", "stop_replay"),
        ("observe-v4", "observe_cost"),
        ("rows-v4", "row_study"),
        ("reveal-v4-transfer", "reveal_study"),
    ):
        offline(script, "--check", "reports/" + name)
    for version in ("v3", "v4"):
        for policy in ("model", "probe"):
            offline("reveal_study", "--check", f"reports/reveal-{version}-{policy}")
    offline("reveal_study", "--check", "reports/reveal-v4-rows")
    offline("row_guard_study", "--check", "reports/reveal-v4-guard")
    offline("row_guard_study", "--check", "reports/reveal-v4-guidance")
    offline("phrasing_study", "--check", "reports/phrasing-v5")
    offline("directory_review", "--check", "reports/directory-v5")
    offline("transfer_review", "--check", "reports/transfer-v5")
    offline("timetable_review", "--check", "reports/timetable-v5")
    offline("format_example_study", "--check-all", "reports")
    offline("lookup_review", "--check", "reports/lookup-v5")
    offline("multikey_review")
    offline("panel_results")
    offline("panel_replay", "--dev")
    offline("panel_replay")
    offline("table_lookup_study", "--check", "reports/table-v10/observations.json")
    offline("price_review", "--check", "reports/prices-v5")
    offline("check_receipts")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--comparisons-only", action="store_true", help="仅核对商城和 MiniWoB++ 配对文件"
    )
    parser.add_argument(
        "--create-comparisons", action="store_true", help="仅写入尚不存在的配对文件"
    )
    args = parser.parse_args()
    if not args.comparisons_only:
        # decision_study imports check_navigation with the archived package on
        # sys.path. Page builders need the current package and its newer models.
        import check_showcase

        check_showcase.verify()
        verify_benchmarks()
        verify_studies()
        verify_decisions()
    for path, expected in comparison_files().items():
        if args.create_comparisons and not path.exists():
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as file:
                file.write(expected)
        if expected != path.read_bytes():
            raise ValueError(f"配对结果需要复核 {path.name}")
    if not args.comparisons_only:
        offline("field_report", "--check")
    print("可靠性实验核对完成" if not args.comparisons_only else "配对文件核对完成")


if __name__ == "__main__":
    main()
