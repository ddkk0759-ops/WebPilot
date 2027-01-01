"""Check the local site, external grading rule and preserved paired inputs."""

import importlib
import shutil
from pathlib import Path

import pytest

from webpilot.models import Observation

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ROOT / "reports" / "directory-v5"
WORDING = ROOT / "reports" / "phrasing-v5"


@pytest.fixture
def site(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("directory_site")


def test_goals_cannot_change_the_page_or_put_an_answer_in_an_open_listing(site):
    cases = site.schedule()
    assert len(cases) == len({v.key for v in cases}) == 24
    pages = {}
    for v in cases:
        network = site.HoursSite(v)
        screen = network.page("/hours")
        assert pages.setdefault((v.category, v.shift), screen) == screen
        assert screen.count('href="/site/') == 3 and screen.count(v.directory.label) == 4
        assert v.directory.label not in v.request().goal
        assert network.page(f"/site/{v.shift}") is None
        assert network.page("/site/4") is None
        if v.available:
            assert v.expected not in screen
            assert v.expected in network.page(f"/site/{v.target}")
            assert v.correct(v.expected.replace(":", "："))
            assert v.correct(v.name + "的" + v.directory.fact + "为" + v.expected + "。")
        else:
            assert v.expected in screen and v.destination == site.HOME
        assert v.correct(v.expected)
        for candidate in ("不是" + v.expected, v.expected + " 或者 21:00", v.expected + "0", ""):
            assert not v.correct(candidate)
    assert len(set(pages.values())) == 6


def test_archive_order_and_navigation_history_are_checked_separately(site, tmp_path):
    study = importlib.import_module("directory_study")
    src = RECORDS / "time"
    records = (src / "runs.jsonl").read_bytes().splitlines()
    first = study.Entry.model_validate_json(records[0])
    visit = site.schedule()[0]
    assert study.assess(src, visit, first).direct
    first.opened = [site.ORIGIN + "/site/2"]
    score = study.assess(src, visit, first)
    assert score.passed and score.wrong_site and not score.direct
    first.opened = ["https://other.test"]
    with pytest.raises(ValueError):
        study.assess(src, visit, first)
    trace = src / (first.key + ".zip")
    (tmp_path / trace.name).write_bytes(trace.read_bytes()[:-4])
    with pytest.raises(ValueError, match="顺序或内容"):
        study.assess(tmp_path, visit, first)
    shutil.copy(src / "protocol.json", tmp_path)
    (tmp_path / "runs.jsonl").write_bytes(records[0])
    with pytest.raises(ValueError, match="不完整"):
        study.read(tmp_path, importlib.import_module("reproduce").V5_TIME, partial=True)


def test_missing_open_site_visit_is_not_an_answer(site):
    study = importlib.import_module("directory_study")
    src = RECORDS / "time"
    record = study.Entry.model_validate_json((src / "runs.jsonl").read_bytes().splitlines()[2])
    assert study.assess(src, site.schedule()[2], record).passed
    record.opened = []
    with pytest.raises(ValueError):
        study.assess(src, site.schedule()[2], record)


def test_paired_prompts_preserve_reduced_control_and_reject_a_relabelled_answer(site, tmp_path):
    study = importlib.import_module("phrasing_study")
    rows = study.records(WORDING, "v4")
    assert len({r.request for r in rows}) == 32
    for left, right in zip(rows, study.records(WORDING, "v5"), strict=True):
        if not left.full:
            assert left.request == right.request
    row = rows[0]
    page = Observation.model_validate_json((WORDING / (row.key + ".json")).read_bytes())
    row.correct = not row.correct
    with pytest.raises(ValueError, match="作答得分"):
        row.check_action(page, study.TASKS[row.key.split("-")[0]][1])
    shutil.copytree(WORDING, tmp_path, dirs_exist_ok=True)
    (tmp_path / "list-0.png").write_bytes(b"")
    with pytest.raises(ValueError, match="原始记录"):
        study.check(tmp_path)
