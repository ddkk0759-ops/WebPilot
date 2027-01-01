"""External field assertions must not change the shape of old recordings."""

import pytest
from pydantic import ValidationError

from webpilot.models import Check, FieldEvidence, FieldQuery, RunRequest


def test_field_query_is_opt_in_for_the_external_cli_only():
    assert "verify_field" not in RunRequest(scenario="backpack").model_dump()
    assert "field_evidence" not in Check(passed=False, detail="未知").model_dump()
    query = FieldQuery(name="末班车")
    with pytest.raises(ValidationError, match="外部只读"):
        RunRequest(scenario="backpack", verify_field=query)
    with pytest.raises(ValidationError, match="外部只读"):
        RunRequest(goal="查末班车", policy="model", verify_field=query)
    with pytest.raises(ValidationError, match="模型策略"):
        RunRequest(goal="查首班车", start_url="https://reading.example/", verify_field=query)


@pytest.mark.parametrize(
    "invalid",
    [
        {"name": "\t "},
        {"name": "x" * 101},
        {"name": "站名", "where": {"column": "站名", "value": "西门"}},
        {"name": "车次", "where": {"column": "站名", "value": ""}},
        {"name": "车次", "where": {"column": "", "value": "a"}},
        {"name": "车次", "where": {"column": "站名", "value": "a" * 201}},
        {"name": "车次", "where": {"value": "a"}},
        {"name": "车次", "selector": "table"},
    ],
)
def test_malformed_or_partial_criteria_are_not_dropped(invalid):
    with pytest.raises(ValidationError):
        FieldQuery.model_validate(invalid)


def test_evidence_describes_a_single_successful_check():
    record = {"name": "车次", "block": 1, "row": 2, "column": 2}
    proof = FieldEvidence.model_validate({**record, "source": "definition"})
    assert Check(passed=True, detail="通过", field_evidence=proof).field_evidence == proof
    with pytest.raises(ValidationError, match="字段位置"):
        Check(passed=False, detail="未确认", field_evidence=proof)
    with pytest.raises(ValidationError, match="字段位置"):
        Check(passed=True, independent=False, detail="未知", field_evidence=proof)
    with pytest.raises(ValidationError, match="定位条件"):
        FieldEvidence.model_validate({**record, "source": "table"})
    with pytest.raises(ValidationError):
        FieldEvidence.model_validate({**record, "source": "definition", "row": 0})
