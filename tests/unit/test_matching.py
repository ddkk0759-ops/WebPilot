"""A repeated selector cannot silently weaken the requested assertion."""

import importlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from webpilot.cli import field_query, parser
from webpilot.models import Check, FieldClarification, FieldQuery

ROOT = Path(__file__).resolve().parents[2]
A = {"column": "站点", "value": "西门"}
B = {"column": "方向", "value": "返程"}


def options(*flags):
    args = parser().parse_args(["run", "--goal", "读表", *flags])
    return field_query(args.verify_field, args.where)


def test_repeated_options_preserve_all_predicates_and_the_single_filter_format():
    q = options("--verify-field", "末班车", "--where", " 站点 ＝ 西门 ", "--where", "方向=返程")
    assert q.model_dump(mode="json") == {"name": "末班车", "where": [A, B]}
    assert [c.column for c in q.conditions] == ["站点", "方向"]
    assert FieldQuery.model_validate_json(q.model_dump_json()) == q
    single = options("--verify-field", "末班车", "--where", "站点=西门")
    assert single.model_dump()["where"] == A
    assert single == field_query("末班车", "站点=西门")
    assert field_query("编号", ["楼层=三楼", "标记=上=下"]).conditions[1].value == "上=下"
    assert field_query("还书处", None).conditions == ()
    assert options() is None


@pytest.mark.parametrize(
    "flags",
    [
        ("--verify-field", "次班车"),
        ("--where", "方向=返程", "--where", " 方向 =去程"),
        ("--where", "方向=返程", "--where", "方向=返程"),
        ("--where", "方向=返程", "--where", "末班车=22:00"),
        ("--where", "方向=返程", "--where", "站点="),
        ("--where", "缺值", "--where", "方向=返程"),
        tuple(value for i in range(5) for value in ["--where", f"第{i}列=内容"]),
    ],
)
def test_reject_the_whole_assertion_on_unsupported_or_conflicting_arguments(flags):
    with pytest.raises(ValueError):
        options("--verify-field", "末班车", *flags)


@pytest.mark.parametrize(
    "invalid",
    [
        [],
        [A, None],
        [A, A],
        [A, B, {"column": " 方向 ", "value": "去程"}],
        [A, B, {"column": " 末班车 ", "value": "去程"}],
        [{"column": str(i), "value": "值"} for i in range(5)],
    ],
)
def test_invalid_python_conditions_are_not_partially_applied(invalid):
    with pytest.raises(ValidationError):
        FieldQuery(name="末班车", where=invalid)


def test_suggestions_are_unverified_without_a_returned_choice_or_arbitrary_header():
    fields = {"name": "方向", "matches": 2, "block": 1, "column": 3}
    hint = FieldClarification(**fields)
    check = Check(passed=False, independent=False, detail="有多行", field_clarification=hint)
    assert check.field_evidence is None
    assert check.model_dump()["field_clarification"] == fields
    for update in [{"name": "登录领取优惠券"}, {"matches": 1}, {"value": "返程"}]:
        with pytest.raises(ValidationError):
            FieldClarification(**{**fields, **update})
    for update in [{"passed": True}, {"independent": True}, {"evidence": ["网址"]}]:
        with pytest.raises(ValidationError):
            Check.model_validate({**check.model_dump(), **update})


def test_conjunction_study_retains_old_failures_and_every_fixed_question(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    study = importlib.import_module("matching_study")
    assert len({case.id for case in study.examples()}) == 112
    old, new = [
        json.loads((study.DATA / f"{version}.json").read_text("utf-8"))
        for version in ("before", "after")
    ]
    assert old["manifest"] == new["manifest"] == study.MANIFEST == study.manifest()
    assert old["browser"] == new["browser"]
    for item in (old, new):
        assert study.score(item["rows"]) == item["scores"]
    assert old["scores"]["conditions_changed"] == 96
    assert old["scores"]["false_accept"] == 16
    assert new["scores"]["exact"] == 112
    assert new["scores"]["false_accept"] == 0
    assert new["scores"]["conditions_changed"] == 0
    with pytest.raises(ValueError):
        study.score(new["rows"][1:])
