"""Small file handling, query validation, and manual clarification stay local."""

import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from pydantic import ValidationError

from webpilot import cli
from webpilot.browser import lookup
from webpilot.browser.fields import UNAVAILABLE
from webpilot.models import Check, FieldClarification, FieldEvidence


def test_downloadable_sample_reproduces_built_in_data():
    example = Path(__file__).resolve().parents[2] / "examples/shuttle.csv"
    assert lookup.read_csv(example) == lookup.render_table(lookup.SAMPLE)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "至少一行"),
        ("站点,末班车", "至少一行"),
        ("站点\n西门", "2 到 12"),
        ("站点, 站点 \n西门,18:20", "重名"),
        ("站点,末班车\n西门", "列数"),
        ("站点,末班车\n西门,", "可见字符"),
        ('站点,末班车\n"西门,18:20', "引号"),
        ("站点,末班车\n西门,\x1b[31m", "可见字符"),
        ("站点,末班车\n西门," + "A" * 61, "可见字符"),
        ("站点,末班车\n" + "西门,18:20\n" * 16, "16 行"),
        (",".join(str(i) for i in range(13)), "2 到 12"),
        (",".join(str(i) for i in range(12)) + "\n" + ("a," * 11 + "a\n") * 10, "128 格"),
    ],
)
def test_file_shape_is_checked_before_starting_a_browser(content, message):
    with pytest.raises(ValueError, match=message):
        lookup.render_table(content)


def test_cell_text_cannot_add_markup_or_change_a_delimiter(tmp_path):
    table = tmp_path / "sample.csv"
    table.write_text('车站,备注\n"旧城, 新城","<a href=""x"">按钮</a>"\n', encoding="utf-8-sig")
    html = lookup.read_csv(table)
    assert "旧城, 新城" in html and "&lt;a" in html and "<a href" not in html
    assert html.count("<td>") == 2
    assert "default-src 'none'" in html
    tab = tmp_path / "sample.TSV"
    tab.write_text("班次\t说明\n去程\t室内, 室外", encoding="utf-8")
    assert "<td>室内, 室外</td>" in lookup.read_csv(tab)
    table.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="UTF-8"):
        lookup.read_csv(table)
    table.write_bytes(b"0" * (lookup.LIMIT + 1))
    with pytest.raises(ValueError, match="64 KiB"):
        lookup.read_csv(table)
    with pytest.raises(ValueError, match="文件"):
        lookup.read_csv(tmp_path)


def test_unverified_result_cannot_include_the_provisional_cell():
    with pytest.raises(ValidationError):
        lookup.TableResult(
            status="unverified", answer="18:20", check=Check(passed=False, detail="缺证据")
        )
    with pytest.raises(ValidationError):
        lookup.TableResult(
            status="succeeded", answer="18:20", check=Check(passed=True, detail="缺位置")
        )


@pytest.fixture
def table_cli(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls = []
    states = []

    @asynccontextmanager
    async def browser(settings):
        states.append("opened")
        yield object()
        states.append("closed")

    async def fake_local(browser, query, html):
        calls.append(query)
        if len(query.conditions) == 1:
            hint = (
                None
                if query.name == "首班车"
                else FieldClarification(name="方向", block=1, column=2, matches=2)
            )
            check = Check(
                passed=False,
                independent=False,
                detail=UNAVAILABLE["ambiguous"],
                field_clarification=hint,
            )
            return lookup.TableResult(
                status="unverified", answer=None, check=check, ambiguous_rows=2
            )
        evidence = FieldEvidence(**query.model_dump(), source="table", block=1, row=3, column=5)
        return lookup.TableResult(
            status="succeeded",
            answer="18:20",
            check=Check(passed=True, detail="同行", field_evidence=evidence),
        )

    monkeypatch.setattr(cli, "chromium", browser)
    monkeypatch.setattr(lookup, "lookup_local", fake_local)
    monkeypatch.setattr(cli.Settings, "load", lambda: pytest.fail("离线查表不读取模型环境"))
    monkeypatch.setattr(cli, "run", lambda *a, **kw: pytest.fail("查表不能启动智能体"))

    def invoke(*flags, field="末班车"):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "webpilot",
                "table",
                "--sample",
                "--field",
                field,
                "--where",
                "站点=西门口",
                *flags,
            ],
        )
        return cli.main()

    return invoke, calls, states


def test_only_explicit_interactive_queries_can_add_a_condition(table_cli, monkeypatch, capsys):
    invoke, calls, states = table_cli
    assert invoke() == 2
    assert "--where '方向=" in capsys.readouterr().out
    assert invoke("--json") == 2
    data = json.loads(capsys.readouterr().out)
    assert data["answer"] is None and data["model_calls"] == 0
    assert data["check"]["field_clarification"]["name"] == "方向"

    def clarify(prompt):
        assert states[-1] == "closed" and "方向" in prompt
        return "返程"

    monkeypatch.setattr("builtins.input", clarify)
    assert invoke("--ask") == 0
    assert "18:20" in capsys.readouterr().out
    assert len(calls) == 4
    assert [(c.column, c.value) for c in calls[-1].conditions] == [
        ("站点", "西门口"),
        ("方向", "返程"),
    ]
    assert states == ["opened", "closed"] * 4


@pytest.mark.parametrize("answer", ["", "  ", None])
def test_blank_or_end_of_input_never_retries(table_cli, monkeypatch, answer):
    invoke, calls, _ = table_cli

    def clarify(prompt):
        if answer is None:
            raise EOFError
        return answer

    monkeypatch.setattr("builtins.input", clarify)
    assert invoke("--ask") == 2
    assert len(calls) == 1


def test_no_approved_column_demands_an_explicit_extra_pair(table_cli, monkeypatch, capsys):
    invoke, calls, states = table_cli
    prompts = []

    def supply(prompt):
        assert states[-1] == "closed"
        prompts.append(prompt)
        return "日期＝周六"

    monkeypatch.setattr("builtins.input", supply)
    assert invoke("--ask", field="首班车") == 0
    assert len(prompts) == 1 and "列名=值" in prompts[0]
    assert calls[-1].conditions[-1].column == "日期"
    assert calls[-1].conditions[-1].value == "周六"
    capsys.readouterr()
    monkeypatch.setattr("builtins.input", lambda _: "周六")
    assert invoke("--ask", field="首班车") == 1
    assert len(calls) == 3
    assert "18:20" not in capsys.readouterr().out


def test_table_flag_conflicts_do_not_open_a_browser(table_cli):
    invoke, calls, _ = table_cli
    assert invoke("--where", "站点=西门") == 2
    assert invoke("--where", "末班车=18:20") == 2
    assert invoke("--field", "首班车") == 1
    with pytest.raises(SystemExit):
        invoke("--json", "--ask")
    with pytest.raises(SystemExit):
        invoke("--url", "https://example.org/")
    assert not calls
