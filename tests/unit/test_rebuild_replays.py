"""A new renderer must never silently replace the historical evidence."""

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def examples(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    module = importlib.import_module("rebuild_replays")
    monkeypatch.setattr(module, "SOURCES", {"click-link": module.SOURCES["click-link"]})
    original = (module.EXAMPLES / "click-link.html").read_bytes()
    monkeypatch.setattr(module, "EXAMPLES", tmp_path)
    return module, tmp_path / "click-link.html", original


def test_refresh_preserves_record_and_ignores_extra_exports(examples):
    module, page, original = examples
    page.write_bytes(original.replace(b"</body>", b"<!-- old bundle --></body>"))
    extra = page.with_name("custom.html")
    extra.write_bytes(b"leave alone")
    assert module.pending().keys() == {page}
    module.refresh(module.pending())
    assert page.read_bytes() == original
    assert not module.pending()
    assert extra.read_bytes() == b"leave alone"


def test_report_data_changes_block_refresh_and_late_edits_survive(examples):
    module, page, original = examples
    edited = original.replace(module.RECORD, module.RECORD + b" ")
    page.write_bytes(edited)
    with pytest.raises(ValueError, match="任务、步骤或截图"):
        module.pending()
    assert page.read_bytes() == edited
    page.write_bytes(original + b"\n")
    changes = module.pending()
    page.write_bytes(b"late edit")
    with pytest.raises(ValueError, match="检查期间"):
        module.refresh(changes)
    assert page.read_bytes() == b"late edit"
    assert list(page.parent.iterdir()) == [page]


def test_only_one_complete_record_can_be_refreshed(examples):
    module, _, original = examples
    for broken in (b"raw", original + original, module.RECORD + b"{}"):
        with pytest.raises(ValueError, match="回放数据"):
            module.record(broken)
