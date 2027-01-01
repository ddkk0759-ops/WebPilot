"""Use real store pages with a metered stand-in for the model; no network service needed."""

from datetime import UTC, datetime

import pytest

from webpilot.agent.completion import ReceiptTracker
from webpilot.agent.local import LocalPlanner
from webpilot.browser.session import BrowserSession
from webpilot.config import Settings
from webpilot.eval.benchmark import metadata
from webpilot.eval.report import Experiment, Report, TraceCollector, Trial, summarize
from webpilot.lab.intent import prepare_request
from webpilot.models import Mode, RunRequest, Status, Usage
from webpilot.runtime import run
from webpilot.storage import Journal, Recorder
from webpilot.web.replay import zip_trace
from webpilot.web.trace import read_trace

pytestmark = pytest.mark.browser


class MeteredPlanner:
    def __init__(self):
        self.plan = LocalPlanner()
        self.calls = 0
        self.usage = Usage()

    async def decide(self, turn):
        self.calls += 1
        self.usage = Usage(calls=1, input_tokens=45, output_tokens=30)
        return await self.plan.decide(turn)


async def exercise(browser, tmp_path, **fields):
    request = prepare_request(RunRequest(policy="model", seed=42, record=False, **fields))
    settings = Settings()
    journal = Journal(tmp_path)
    uid = journal.create(request, model=settings.model).id
    journal.transition(uid, Status.RUNNING)
    planner = MeteredPlanner()
    result = await run(
        request,
        settings=settings,
        browser=browser,
        planner=planner,
        run_id=uid,
        events=Recorder(journal, uid),
    )
    journal.finish(result)
    view, steps = journal.archive(uid)
    assert result.status == Status.SUCCEEDED, (result.reason, result.answer)
    assert result.check.passed and result.check.independent
    assert planner.calls == result.metrics.usage.calls
    assert planner.calls * 75 == result.metrics.usage.tokens
    assert planner.calls + result.metrics.receipt_answers + result.metrics.navigation_reuses == len(
        steps
    )
    return view, steps


@pytest.mark.parametrize(
    ("case", "writes"),
    [
        ("booking", 1),
        ("coupon", 2),
        ("blue", 1),
        ("color", 1),
        ("backpack", 1),
        ("lantern", 1),
        ("tracking", 0),
        ("compare", 0),
    ],
)
async def test_only_verified_visible_receipts_skip_the_last_call(browser, tmp_path, case, writes):
    view, steps = await exercise(
        browser,
        tmp_path,
        scenario=case,
        finish_from_receipt=True,
        reuse_navigation=True,
        stop_on_evidence=True,
    )
    expected = case != "compare"
    assert view.result.check.assessment.commits == writes
    assert view.metrics.receipt_answers == int(expected)
    end = steps[-1]
    assert end.decision.receipt_answer == expected
    assert (end.usage == Usage()) == expected
    assert end.decision.action.value == view.result.answer
    path = tmp_path / "trace.zip"
    path.write_bytes(zip_trace(view, steps))
    loaded, events = read_trace(path)
    assert loaded.metrics == view.metrics and events[-1].decision == end.decision
    if not expected:
        return

    # Reconstructability is not the same as authenticity. Check consistency with
    # recorded prior steps, both channels, controls, decision, accounting and result.
    def reject(mutator):
        bad = [s.model_copy(deep=True) for s in events]
        mutator(bad)
        path.write_bytes(zip_trace(view, bad))
        with pytest.raises(ValueError):
            read_trace(path)

    reject(lambda ss: setattr(ss[-1].decision.action, "value", "未核实的回答"))
    reject(lambda ss: setattr(ss[-1], "usage", Usage(calls=1)))
    reject(lambda ss: setattr(ss[-2], "decision", None))
    reject(lambda ss: setattr(ss[-1].observation, "ax", "信息已过期"))
    reject(lambda ss: setattr(ss[-1].decision, "receipt_answer", False))
    if case == "coupon":
        reject(lambda ss: setattr(ss[-2].outcome.effect, "after", "已使用 HIKE9999"))
        reject(
            lambda ss: setattr(
                ss[-1].observation, "text", ss[-1].observation.text.replace("−¥", "¥")
            )
        )
    if case == "booking":
        reject(
            lambda ss: setattr(
                ss[-1].observation, "text", ss[-1].observation.text.replace("周日", "周六")
            )
        )
        reject(lambda ss: setattr(ss[-2].outcome.effect, "interruption", "timeout"))
    if case == "tracking":
        reject(
            lambda ss: setattr(
                ss[-1].observation, "text", ss[-1].observation.text.replace("QY-1042", "QY-2208")
            )
        )
    if case == "blue":
        reject(
            lambda ss: setattr(
                ss[-1].observation, "text", ss[-1].observation.text.replace("蓝色", "橙色")
            )
        )
    if case == "lantern":
        reject(
            lambda ss: setattr(
                ss[-1].observation, "text", ss[-1].observation.text.replace("¥149", "¥39", 1)
            )
        )
        reject(
            lambda ss: setattr(
                next(e for e in ss[-1].observation.elements if e.name == "数量"), "value", "2"
            )
        )
        reject(lambda ss: setattr(ss[-1].observation, "ax", ss[-1].observation.ax + "\n运费 ¥10"))


@pytest.mark.parametrize(
    "options",
    [
        {"scenario": "lantern"},
        {"scenario": "tracking", "finish_from_receipt": True, "expect_text": "QY-1042"},
        {"goal": "加购一件晨光露营灯，打开购物袋", "finish_from_receipt": True},
    ],
)
async def test_no_shortcut_by_default_for_additional_conditions_or_unrequested_answers(
    browser, tmp_path, options
):
    view, steps = await exercise(browser, tmp_path, **options)
    assert not view.metrics.receipt_answers and steps[-1].usage.calls == 1


@pytest.mark.parametrize("change", ["missing", "mismatch", "truncated", "dialog", "vision", "tab"])
async def test_disagreement_on_the_second_read_falls_back_to_the_planner(
    browser, tmp_path, monkeypatch, change
):
    reads = 0
    original = BrowserSession.reread_for_answer

    async def reread(session, old, confirmed):
        nonlocal reads
        reads += 1
        assert confirmed == frozenset({"bag_add"})
        fresh = await original(session, old, confirmed)
        assert fresh
        if change == "missing":
            return None
        if change == "mismatch":
            fresh.ax = fresh.ax.replace("149", "199")
        if change == "truncated":
            fresh.truncated = True
        if change == "dialog":
            fresh.modal = True
        if change == "vision":
            fresh.channels.append("vision")
        if change == "tab":
            fresh.url = "https://external.invalid/bag"
        return fresh

    monkeypatch.setattr(BrowserSession, "reread_for_answer", reread)
    view, steps = await exercise(browser, tmp_path, scenario="lantern", finish_from_receipt=True)
    assert reads == 1 and not view.metrics.receipt_answers and steps[-1].usage.calls == 1


async def test_scoped_order_readback_has_a_single_use_and_no_extra_fields(browser, tmp_path):
    view, steps = await exercise(
        browser,
        tmp_path,
        goal="只查订单 QY-1042 的物流状态，别显示取件码。",
        finish_from_receipt=True,
    )
    assert view.result.answer == "QY-1042 物流状态 派送中。"
    assert view.metrics.receipt_answers == 1 and not steps[-1].usage.calls
    tracker = ReceiptTracker(view.request)
    for step in steps[:-1]:
        tracker.record(step.observation, step.decision, step.outcome)
    assert tracker.propose(steps[-1].observation) == steps[-1].decision
    tracker.record(steps[-1].observation, steps[-1].decision, steps[-1].outcome)
    assert tracker.propose(steps[-1].observation) is None


async def test_receipt_report_and_resume_validate_usage_and_previous_step(browser, tmp_path):
    view, steps = await exercise(browser, tmp_path, scenario="coupon", finish_from_receipt=True)
    collector = TraceCollector(record_usage=True)
    for step in steps:
        await collector.completed(step, view.metrics)
    row = Trial(case="coupon", seed=42, mode=Mode.AUTO, result=view.result, trace=collector.trace)
    plan = Experiment(
        suite="lab", policy="model", cases=("coupon",), modes=(Mode.AUTO,), finish_from_receipt=True
    )
    report = Report(
        manifest=metadata(plan, Settings()),
        finished_at=datetime.now(UTC),
        summaries=[summarize(Mode.AUTO, [row])],
        trials=[row],
    )
    assert "receipt_answers" in report.csv_text().splitlines()[0]
    assert "1 次通过独立核验" in report.markdown()
    row.verify_receipt_usage(plan)
    with pytest.raises(ValueError, match="未启用"):
        row.verify_receipt_usage(plan.model_copy(update={"finish_from_receipt": False}))
    for change in ("count", "action", "calls", "tokens", "effect", "step", "answer"):
        tampered = row.model_copy(deep=True)
        if change == "count":
            tampered.result.metrics.receipt_answers = 0
        elif change == "action":
            tampered.trace[-1].tool = "click"
        elif change == "calls":
            tampered.trace[-1].usage.calls = 1
        elif change == "tokens":
            tampered.trace[0].tokens = 42
        elif change == "effect":
            tampered.trace[-2].effect = None
        elif change == "step":
            tampered.trace.pop()
        else:
            tampered.trace[-1].value = "附加说明"
        with pytest.raises(ValueError, match="回执"):
            tampered.verify_receipt_usage(plan)
