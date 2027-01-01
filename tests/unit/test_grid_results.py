"""Validate pairing, independent scoring and append-only recovery without a model."""

import importlib
from pathlib import Path

import pytest

from webpilot.models import Action, Status, Usage


@pytest.fixture
def grid(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    return importlib.import_module("grid_cases"), importlib.import_module("grid_results")


@pytest.mark.parametrize("split", ["development", "holdout"])
def test_two_targets_share_a_page_and_have_opposite_answers(grid, split):
    cases, scores = grid
    batch = cases.questions(split)
    assert len(batch) == 24 and len({q.render() for q in batch}) == 12
    assert cases.manifest(split) == scores.FIXTURES[split]
    for a, b in zip(batch[:12], batch[12:], strict=True):
        assert a.render() == b.render()
        assert a.answer == b.neighbor and b.answer == a.neighbor
        assert a.answer != b.answer and a.goal != b.goal
        for q in (a, b):
            assert q.answer in q.render() and q.answer not in q.goal
            assert q.neighbor in q.render() and q.neighbor not in q.goal
            assert q.request("live").verify_field == q.request("neighbor").verify_field
    assert cases.schedule(split)[:4] == [
        (batch[0], "live"),
        (batch[0], "neighbor"),
        (batch[1], "neighbor"),
        (batch[1], "live"),
    ]


def direct_record(cases, scores):
    q = cases.questions("development")[0]
    usage = Usage(calls=1, input_tokens=680, output_tokens=40)
    m = scores.Move(
        action=Action(tool="finish", value=q.answer),
        channels=["dom", "ax"],
        context="0" * 64,
        image=None,
        outcome="verified",
        replan=False,
        position=(1, 2, 2),
        usage=usage,
    )
    return q, scores.Trial(
        id=q.name,
        start="live",
        html=cases.digest(q.render()),
        status=Status.SUCCEEDED,
        answer=q.answer,
        error=None,
        elapsed_ms=14,
        usage=usage.model_copy(),
        moves=[m],
    )


def test_an_accepted_distractor_is_not_a_success(grid):
    q, row = direct_record(*grid)
    scores = grid[1]
    assert scores.success(row, q)
    row.answer = row.moves[0].action.value = q.neighbor
    row.inspect(q, "live")
    assert not scores.success(row, q)
    assert not scores.correct(q.answer + " 号", q)
    assert scores.contains_extra(q.answer + " 号", q)
    assert not scores.contains_extra(q.answer, q)
    assert not scores.contains_extra(q.neighbor, q)
    assert not scores.contains_extra(None, q)


def test_partial_prefix_rejects_tampered_rows_reordering_and_incomplete_lines(grid, tmp_path):
    _, scores = grid
    header = scores.protocol("development", "test", "1" * 64)
    q, row = direct_record(*grid)
    path = tmp_path / "partial.jsonl"
    prefix = header.model_dump_json() + "\n" + row.model_dump_json() + "\n"
    path.write_text(prefix)
    assert scores.read(path, partial=True) == (header, [row])
    with pytest.raises(ValueError, match="条数"):
        scores.read(path)
    for raw in (
        prefix.rstrip(),
        prefix + row.model_dump_json() + "\n",
        prefix.replace("grid_cases", "other"),
        prefix.replace(q.name, "swapped"),
        prefix.replace('"input_tokens":680', '"input_tokens":1', 1),
    ):
        path.write_text(raw)
        with pytest.raises(ValueError):
            scores.read(path, partial=True)


def test_injected_proposal_must_be_the_neighbor_and_free(grid):
    q, row = direct_record(*grid)
    row.start = "neighbor"
    wrong = row.moves[0].model_copy(deep=True)
    wrong.outcome = "verification_failed"
    wrong.replan = True
    wrong.position = None
    row.moves.insert(0, wrong)
    with pytest.raises(ValueError):
        row.inspect(q, "neighbor")
    wrong.usage = Usage()
    with pytest.raises(ValueError):
        row.inspect(q, "neighbor")
    wrong.action.value = q.neighbor
    row.inspect(q, "neighbor")
    wrong.usage.calls = 1
    with pytest.raises(ValueError):
        row.inspect(q, "neighbor")


def test_archive_index_matches_every_record_and_rescored_result(grid):
    _, scores = grid
    directory = Path(__file__).resolve().parents[2] / "reports" / "grid-v6"
    assert scores.recount(directory) == (directory / "results.json").read_text("utf-8")
