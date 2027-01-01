"""Exercise the CLI entry point without model, internet or database side effects."""

import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

from webpilot import cli
from webpilot.lab.scenarios import SCENARIOS
from webpilot.models import Check, Metrics, RunResult, Status
from webpilot.storage import Journal


@pytest.fixture
def invoke(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("WEBPILOT_"):
            monkeypatch.delenv(key)

    def call(*args):
        monkeypatch.setattr(sys, "argv", ["webpilot", *args])
        return cli.main()

    return call


def test_cli_lists_scenarios_and_checks_inputs_before_issuing_work(invoke, capsys):
    assert invoke("list") == 0
    output = capsys.readouterr().out
    assert "MiniWoB++" in output and all(task in output for task in SCENARIOS)
    assert invoke("bench", "--resume") == 1
    assert "--out" in capsys.readouterr().err
    assert invoke("run", "--case", "booking", "--action-timeout-ms", "0") == 2
    assert "action_ms" in capsys.readouterr().err
    assert invoke("run", "--goal", "读取", "--start-url", "https://test.invalid/") == 2
    assert invoke("run", "--case", "booking", "--no-history", "--replay", "out.html") == 1
    assert not Path("out.html").exists()
    assert not Path(".webpilot").exists()


@pytest.mark.parametrize(
    ("status", "code"),
    [(Status.SUCCEEDED, 0), (Status.UNVERIFIED, 2), (Status.FAILED, 1)],
)
def test_cli_exit_codes_and_structured_output(invoke, capsys, status, code, monkeypatch):
    async def simulate(request, **kwargs):
        assert request.goal == SCENARIOS["compare"].goal
        assert not request.record and not kwargs["run_id"]
        assert request.budget.action_ms == 4000
        return RunResult(id="unit", status=status, goal=request.goal, metrics=Metrics())

    monkeypatch.setattr(cli, "run", simulate)
    assert (
        invoke("run", "--case", "compare", "--no-history", "--action-timeout-ms", "4000", "--json")
        == code
    )
    result = json.loads(capsys.readouterr().out)
    assert result["id"] == "unit" and result["status"] == status
    assert not Path(".webpilot").exists()


def test_external_run_never_creates_a_journal(invoke, capsys, monkeypatch):
    async def simulate(request, **kwargs):
        assert request.start_url and not kwargs["run_id"] and not request.record
        assert kwargs["settings"].trust_fake_ip
        return RunResult(id="u", status="unverified", goal=request.goal, metrics=Metrics())

    monkeypatch.setattr(cli, "run", simulate)
    assert (
        invoke(
            "run",
            "--policy",
            "model",
            "--start-url",
            "https://test.invalid/?example=1",
            "--goal",
            "读取网页标题",
            "--trust-fake-ip",
            "--json",
        )
        == 2
    )
    assert "example=1" not in capsys.readouterr().out and not Path(".webpilot").exists()


def test_journal_export_no_overwrite_and_not_found(invoke, capsys, monkeypatch):
    async def simulate(request, **kwargs):
        return RunResult(
            id=kwargs["run_id"],
            status=Status.SUCCEEDED,
            goal=request.goal,
            metrics=Metrics(),
            check=Check(independent=True, passed=True, detail="checked"),
        )

    monkeypatch.setattr(cli, "run", simulate)
    assert invoke("run", "--case", "lantern", "--no-record", "--json") == 0
    uid = json.loads(capsys.readouterr().out)["id"]
    assert Journal(Path(".webpilot")).get(uid).status == Status.SUCCEEDED
    assert invoke("export", uid, "--out", "folder/run.html") == 0
    page = Path("folder/run.html")
    original = page.read_bytes()
    assert b"WebPilot" in original
    assert invoke("export", uid, "--format", "zip", "--out", str(page)) == 1
    assert page.read_bytes() == original
    assert invoke("export", uid, "--format", "zip") == 0
    with zipfile.ZipFile(f"webpilot-{uid[:10]}.zip") as archive:
        assert json.loads(archive.read("run.json"))["id"] == uid
    assert invoke("export", uid, "--format", "summary") == 0
    summary = Path("webpilot-summary.html")
    assert "没有已保存的步骤" in summary.read_text() and uid not in summary.read_text()
    summary.write_text("keep")
    assert invoke("export", uid, "--format", "summary") == 1
    assert summary.read_text() == "keep"
    assert invoke("export", "000") == 1
    assert "完整任务编号" in capsys.readouterr().err
    new = "replays/booking.html"
    assert invoke("run", "--case", "booking", "--replay", new, "--json") == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved["id"] in Path(new).read_text()
    assert invoke("run", "--case", "booking", "--replay", new) == 1
    assert len(Journal(Path(".webpilot")).recent()) == 2


def test_gym_cli_supports_structured_output_and_ephemeral_replay(invoke, capsys, monkeypatch):
    async def fake(task, **kwargs):
        assert task == "click-checkboxes" and kwargs["seed"] == 22
        assert kwargs["mode"] == "auto" and kwargs["policy"] == "model"
        assert kwargs["record"] and kwargs["budget"].steps == 9
        return RunResult(
            id="gym",
            engine="browsergym",
            status="succeeded",
            goal="Select A and click Submit.",
            metrics=Metrics(),
            check=Check(passed=True, detail="positive", evidence=["reward=1"]),
        )

    monkeypatch.setattr(cli, "check_gym", lambda cases: Path.cwd())
    monkeypatch.setattr(cli, "run_gym", fake)
    monkeypatch.setenv("WEBPILOT_API_KEY", "do-not-log-this-test-key")
    task = (
        "gym",
        "--case",
        "click-checkboxes",
        "--seed",
        "22",
        "--policy",
        "model",
        "--max-steps",
        "9",
        "--replay",
        "folder/gym.html",
        "--json",
    )
    assert invoke(*task) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["engine"] == "browsergym" and result["status"] == "succeeded"
    target = Path("folder/gym.html")
    data = target.read_text()
    assert "Select A and click Submit." in data and "reward=1" in data
    assert "do-not-log-this-test-key" not in data and "qwen3-vl-4b" in data
    assert invoke(*task) == 1 and target.read_text() == data
    assert not Path(".webpilot").exists()


def test_gym_cli_validates_seed_mode_and_optional_install(invoke, capsys, monkeypatch):
    def unavailable(cases):
        raise ValueError("测试中未安装评测环境")

    monkeypatch.setattr(cli, "check_gym", unavailable)
    assert invoke("gym", "--case", "enter-text", "--seed", "-1") == 2
    assert "seed" in capsys.readouterr().err
    assert invoke("gym", "--case", "click-test", "--mode", "vision") == 1
    assert "需要模型策略" in capsys.readouterr().err
    assert invoke("gym", "--case", "click-test") == 1
    assert "未安装评测环境" in capsys.readouterr().err


def test_preview_is_text_only_and_has_no_execution_side_effects(invoke, capsys, monkeypatch):
    def forbidden(*args):
        raise AssertionError("指令预览不应启动任务或读取服务配置")

    monkeypatch.setattr(cli.Settings, "load", forbidden)
    monkeypatch.setattr(cli, "run", forbidden)
    assert invoke("preview", "--goal", "加购两件青湖水壶，合计不超过240元") == 0
    out = capsys.readouterr().out
    assert "240 元（2 件共计）" in out and "未执行" in out
    assert invoke("preview", "--goal", "加购两件青湖水壶，250元以内") == 2
    out = capsys.readouterr().out
    assert "2 件合计最多 500 元" in out and "仅为两种草稿" in out
    for name in SCENARIOS:
        assert invoke("preview", "--case", name, "--json") == 0
        data = json.loads(capsys.readouterr().out)
        if name in {"compare", "tracking"}:
            assert not data["operations"]
        if name == "coupon":
            assert data["operations"] == ["bag_add", "redeem"]
        if name == "booking":
            assert data["intent"]["backup"] == "周日 19:00"
    assert invoke("preview", "--goal", "预约周六9点的山野观星", "--json") == 2
    data = json.loads(capsys.readouterr().out)
    assert not data["operations"] and data["intent"] is None
    assert not Path(".webpilot").exists()


def test_field_check_does_not_persist_or_mix_criteria_with_the_goal(invoke, capsys, monkeypatch):
    from webpilot.models import FieldEvidence

    url = "https://reading.example/test?token=never-export"
    goal = "只返回西门的末班车时间。"

    async def simulate(request, **kwargs):
        assert not request.record and not kwargs["run_id"]
        assert request.goal == goal and request.expect_answer is None
        assert request.verify_field.model_dump() == {
            "name": "末班车",
            "where": {"column": "站名", "value": "西门 = 一楼"},
        }
        return RunResult(
            id="u",
            goal=request.goal,
            status=Status.SUCCEEDED,
            answer="22:10",
            check=Check(
                passed=True,
                detail="答案匹配第 1 张表第 2 行第 3 列",
                field_evidence=FieldEvidence(
                    **request.verify_field.model_dump(), source="table", block=1, row=2, column=3
                ),
            ),
            metrics=Metrics(),
        )

    monkeypatch.setattr(cli, "run", simulate)
    args = (
        "run",
        "--policy",
        "model",
        "--start-url",
        url,
        "--goal",
        goal,
        "--verify-field",
        "  末班车 ",
        "--where",
        "站名 ＝ 西门  =  一楼",
    )
    assert invoke(*args, "--json") == 0
    raw = capsys.readouterr().out
    assert "never-export" not in raw
    assert json.loads(raw)["check"]["field_evidence"]["column"] == 3
    assert invoke(*args) == 0
    text = capsys.readouterr().out
    assert "第 2 行第 3 列" in text and "never-export" not in text
    assert not Path(".webpilot").exists()


@pytest.mark.parametrize(
    "args,detail",
    [
        (("--where", "站名=西门"), "--verify-field"),
        (("--verify-field", "首班车", "--where", "站名"), "列名和值"),
        (("--verify-field", "首班车", "--where", "=西门"), "列名和值"),
        (("--verify-field", "首班车", "--where", "站名＝ "), "列名和值"),
        (("--verify-field", "站 名", "--where", "站   名＝西门"), "必须不同"),
    ],
)
def test_bad_field_options_rejected_before_opening_the_browser(invoke, capsys, args, detail):
    assert (
        invoke(
            "run",
            "--policy",
            "model",
            "--start-url",
            "https://reading.example/",
            "--goal",
            "读表",
            *args,
        )
        != 0
    )
    assert detail in capsys.readouterr().err
    assert not Path(".webpilot").exists()


def test_clarification_is_printed_as_a_suggestion_and_keeps_exit_code_two(
    invoke, capsys, monkeypatch
):
    from webpilot.models import FieldClarification

    async def simulate(request, **kwargs):
        assert [c.column for c in request.verify_field.conditions] == ["站点", "方向"]
        assert not request.record and not kwargs["run_id"]
        assert "日期" not in request.goal and "末班车" in request.goal
        note = "存在多个匹配的字段或行，无法确定唯一答案"
        return RunResult(
            id="needs-date",
            goal=request.goal,
            status=Status.UNVERIFIED,
            reason=note,
            answer="21:40",
            metrics=Metrics(),
            check=Check(
                passed=False,
                independent=False,
                detail=note,
                field_clarification=FieldClarification(name="日期", column=3, block=1, matches=2),
            ),
        )

    monkeypatch.setattr(cli, "run", simulate)
    args = (
        "run",
        "--goal",
        "西门返程末班车",
        "--policy",
        "model",
        "--start-url",
        "https://reading.example/table?tag=must-not-export",
        "--verify-field",
        "末班车",
        "--where",
        "站点=西门",
        "--where",
        "方向=返程",
    )
    assert invoke(*args) == 2
    output = capsys.readouterr().out
    assert "找到 2 行" in output and "--where '日期=所需的值'" in output
    assert "must-not-export" not in output
    assert invoke(*args, "--json") == 2
    info = json.loads(capsys.readouterr().out)
    assert info["status"] == "unverified"
    assert info["check"]["field_clarification"] == {
        "name": "日期",
        "column": 3,
        "block": 1,
        "matches": 2,
    }
    assert "field_evidence" not in info["check"] and not Path(".webpilot").exists()
