"""The optional experiment view must never serve a report chosen by an importer."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from webpilot.web import reliability as bundle


@pytest.fixture
def pinned(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    (root / "docs").mkdir(parents=True)
    (root / "reports").mkdir()
    file = root / "docs" / "reliability.html"
    code = b"console.log('bundled')"
    content = b"<html><script>" + code + b"</script></html>"
    file.write_bytes(content)
    stamp = tmp_path / "stamp"
    stamp.write_text(hashlib.sha256(content).hexdigest() + "\n")
    monkeypatch.setattr(bundle, "ROOT", root)
    monkeypatch.setattr(bundle, "STAMP", stamp)
    return file, root / "reports", code


def test_worktree_only_and_snapshot_before_serving(pinned, tmp_path: Path):
    file, reports, code = pinned
    view = bundle.bundled_page(reports)
    assert view and view.content == file.read_bytes() and view.script == bundle.script_hash(code)
    assert not bundle.bundled_page(tmp_path / "imported" / "reports")
    file.write_bytes(b"<script>window.injected = true</script>")
    assert b"window.injected" not in view.content
    assert not bundle.bundled_page(reports)
    file.unlink()
    assert not bundle.bundled_page(reports)


def test_missing_stamp_oversized_and_symlinked_artifacts(pinned, tmp_path, monkeypatch):
    file, reports, _ = pinned
    with monkeypatch.context() as m:
        m.setattr(bundle, "MAX_BYTES", 12)
        assert not bundle.bundled_page(reports)
    elsewhere = tmp_path / "other"
    file.rename(elsewhere)
    file.symlink_to(elsewhere)
    assert not bundle.bundled_page(reports)
    file.unlink()
    elsewhere.rename(file)
    bundle.STAMP.unlink()
    assert not bundle.bundled_page(reports)
