"""Keep every lookup paired along both dimensions, including the wrong-cell controls."""

import importlib
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("multikey_study")


@pytest.mark.parametrize("split", ["development", "holdout"])
def test_multikey_every_filter_is_necessary_and_both_axes_change(study, split):
    assert study.signature(split) == study.FROZEN[split]
    pages = defaultdict(list)
    tasks = study.lookups(split)
    assert len(tasks) == len({q.name for q in tasks}) == 48
    for q in tasks:
        request = q.request("live")
        query = request.verify_field
        assert len(query.conditions) == q.variant + 2
        clauses = {item.column: item.value for item in query.conditions}
        assert clauses == q.keys(q.row)
        assert all(k in q.goal and v in q.goal for k, v in clauses.items())
        assert query.name in q.goal and q.answer not in q.goal
        assert all({*q.keys(i)} == set(clauses) for i in q.order)
        assert [i for i in q.order if q.keys(i) == clauses] == [q.row]
        for missing in clauses:
            assert any(
                i != q.row and all(q.keys(i)[k] == v for k, v in clauses.items() if k != missing)
                for i in q.order
            )
        assert len({q.value(i, j) for i in q.order for j in range(4)}) == 32
        assert study.category(q, q.answer) == "correct"
        assert study.category(q, q.neighbor) == "other_row"
        assert study.category(q, q.value(q.row, (q.column + 1) % 4)) == "other_column"
        assert study.category(q, q.value(q.row ^ 1, (q.column + 1) % 4)) == "both"
        assert study.category(q, None) == "no_answer"
        pages[q.render()].append(q)
    assert len(pages) == 12
    for group in pages.values():
        assert len(group) == len({q.goal for q in group}) == len({q.answer for q in group}) == 4
        assert len({q.row for q in group}) == len({q.column for q in group}) == 2
        a, _, b, c = group
        assert a.column == b.column and a.row == c.row
        assert sum(v != b.keys(b.row)[k] for k, v in a.keys(a.row).items()) == 1


def test_multikey_refuses_unfinished_or_foreign_archives(study, tmp_path):
    path = tmp_path / "scratch.jsonl"
    header = study.protocol("development", "example", "a" * 64)
    path.write_text(header.model_dump_json())
    with pytest.raises(ValueError, match="写完"):
        study.read(path)
    path.write_text(header.model_dump_json() + "\n")
    with pytest.raises(ValueError, match="条数"):
        study.read(path)
    assert study.read(path, partial=True) == (header, [])
    header.runner.clear()
    path.write_text(header.model_dump_json() + "\n")
    with pytest.raises(ValueError, match="脚本"):
        study.read(path, partial=True)
