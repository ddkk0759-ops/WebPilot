"""No network, model, answer keys or benchmark accounts are needed for these probes."""

import importlib
from pathlib import Path

import httpx
import pytest

from webpilot.config import Settings

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    return importlib.import_module("reveal_study")


def test_seeds_authors_and_branches_form_distinct_pairs(study):
    rows = study.schedule()
    assert len({s.key for s in rows}) == len(rows) == 36
    assert len({r.task.branch for r in rows}) == 3
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        assert (a.variant, a.seed, a.task.branch) == (b.variant, b.seed, b.task.branch)
        assert a.task.book.author != b.task.book.author
        assert a.task.book.title == b.task.book.title
    with pytest.raises(ValueError):
        study.schedule((20, 20))
    assert study.control("历史 [3] 查看馆藏\n控件编号\n[31] 悬停", 3) == ""


@pytest.mark.browser
async def test_only_visible_real_controls_reach_prompt_and_archive(browser, study, tmp_path):
    plan = study.Protocol(
        policy="probe",
        seeds=(17,),
        browser=browser.version,
        model="probe",
        code=study.fingerprint_code(),
        harness=study.harness(),
    )
    async with httpx.AsyncClient(trust_env=False) as client:
        for row in study.schedule(plan.seeds)[::2]:
            data = await study.collect(tmp_path, plan, row, browser, Settings(), client)
            score = study.assess(tmp_path, plan, row, data)
            assert score.passed and not score.wrong_detail and score.calls == 0
            assert score.visible
            present = row.variant != "absent"
            assert score.numbered == score.in_context == score.first_correct == present
            if row.variant in {"scroll", "combined", "hover"}:
                assert data.boxes[0] is None
                assert data.boxes[1] and score.steps == 4
            elif row.variant == "absent":
                assert score.steps == 1
            else:
                assert score.steps == 3
            with pytest.raises(ValueError, match="摘要"):
                study.assess(tmp_path, plan, row, data.model_copy(update={"sha256": "x"}))
