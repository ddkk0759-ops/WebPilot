"""Audit grounded context measurements without loading a tokenizer or a model."""

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "reports" / "memory"


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("memory_study")


@pytest.fixture
def samples(study):
    return [
        study.Sample.model_validate_json(line)
        for line in (ARCHIVE / "traces.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def test_archived_prefixes_reconstruct_tables_and_have_no_answer_leakage(study, samples):
    assert len(samples) == 12
    for name, data in study.outputs(samples, source=ARCHIVE).items():
        assert (ARCHIVE / name).read_text(encoding="utf-8") == data
    for sample in samples:
        probe = study.analyze(sample)
        assert probe.hit("all") and probe.hit("actual")
        assert not probe.hit("no_facts")
        assert len(probe.contexts["actual"]) < len(probe.contexts["all"])
        assert len(probe.contexts["tail"]) <= study.BUDGET.context_chars
        assert probe.source < probe.query
        if sample.distractors:
            assert not probe.hit("recent")
            assert probe.query - probe.source > 8
        # Changing the decision at the query and everything after it cannot
        # provide a shortcut into any of the five text variants.
        sample.steps[probe.query - 1].decision.action.value = "LATER_ACTION"
        for step in sample.steps[probe.query :]:
            step.observation.text = "LATER_RECEIPT"
        assert study.analyze(sample).contexts == probe.contexts


def test_study_rejects_invalid_paths_observations_and_incomplete_grids(study, samples):
    with pytest.raises(ValueError, match="样本组合"):
        study.outputs(samples[:-1])
    example = samples[1]
    example.distractors = False
    with pytest.raises(ValueError, match="额外详情页"):
        study.analyze(example)
    example.distractors = True
    step = example.steps[0]
    step.context.text += "额外的内容"
    with pytest.raises(ValueError, match="上下文重算"):
        study.analyze(example)
    step.context.text = step.context.text.removesuffix("额外的内容")
    probe = study.analyze(example)
    example.steps[probe.query - 1].observation.text += probe.fact
    with pytest.raises(ValueError, match="当前页或目标"):
        study.analyze(example)


def test_token_record_keyed_by_exact_input_text(study, tmp_path):
    tokens = study.tokens
    a, b = "优惠码 HIKE263", "优惠码 HIKE263\n"
    target = tmp_path / "stored.json"
    counts = {tokens.digest(a): 6}
    target.write_text(tokens.dump(counts))
    assert tokens.archived([a, a], target) == counts
    with pytest.raises(ValueError, match="分词计数"):
        tokens.archived([b], target)
    target.write_text(tokens.dump({tokens.digest(a): -3}))
    with pytest.raises(ValueError, match="分词计数"):
        tokens.archived([a], target)
