"""Verify hosted replay compression against every portable renderer and step."""

import base64
import gzip
import hashlib
import importlib
import json
import re
from pathlib import Path

import pytest

from webpilot.web.reliability import script_hash

DOCS = Path(__file__).resolve().parents[2] / "docs"
CODE = b"data:text/javascript;base64,"
JPEG = "data:image/jpeg;base64,"


@pytest.fixture
def replay(monkeypatch):
    monkeypatch.syspath_prepend(str(DOCS.parent / "scripts"))
    return importlib.import_module("hosted_replay")


def unpack(page, marker):
    return json.loads(page.split(marker)[1].partition(b"</script>")[0])


def verify_modules(replay, source, output):
    mapping = output.split(b'<script type="importmap">')[1].partition(b"</script>")[0]
    assert script_hash(mapping).encode() in output
    assert b"connect-src 'none'" in output
    assert b"'unsafe-eval'" not in output and b"script-src 'self'" not in output
    imports = json.loads(mapping)["imports"]
    expanded = {}

    def restore(encoded):
        def substitute(match):
            specifier = match[1].decode()
            if specifier not in expanded:
                uri = imports[specifier].encode()
                assert uri.startswith(CODE)
                original = restore(uri[len(CODE) :])
                assert specifier == "webpilot-" + hashlib.sha256(original).hexdigest()
                expanded[specifier] = original
            return b'from "' + CODE + expanded[specifier] + b'"'

        body = base64.b64decode(encoded, validate=True)
        return base64.b64encode(re.sub(rb'from "(webpilot-[a-f0-9]{64})"', substitute, body))

    actual = output.split(replay.MODULE)[1].partition(b'"')[0]
    original = source.split(replay.MODULE)[1].partition(b'"')[0]
    assert restore(actual) == original
    assert expanded.keys() == imports.keys()


def test_rehydrate_all_modules_and_frames_from_their_content_addresses(replay):
    paths = [*DOCS.glob("demos/*.html"), *DOCS.glob("examples/*.html")]
    paths.extend((DOCS / "receipts.html", DOCS / "report.html"))
    originals = {p.relative_to(DOCS).as_posix(): p.read_bytes() for p in paths}
    files = dict(originals)
    replay.hosted_replays(files)
    used = set()
    initial = portable = 0
    for name, source in originals.items():
        output = files[name]
        verify_modules(replay, source, output)
        data = unpack(output, replay.RECORD)
        if data.get("steps"):
            portable += len(gzip.compress(source, 6))
            initial += len(gzip.compress(output, 6))
            if frame := data["steps"][0]["frame"]:
                initial += len(files[frame.removeprefix("../")])
        for step in data.get("steps", []):
            if step["frame"] is None:
                continue
            assert re.fullmatch(r"\.\./frames/[0-9a-f]{64}\.jpg", step["frame"])
            key = step["frame"][3:]
            used.add(key)
            assert hashlib.sha256(files[key]).hexdigest() == Path(key).stem
            step["frame"] = JPEG + base64.b64encode(files[key]).decode()
        assert data == unpack(source, replay.RECORD)
    assert used == files.keys() - originals.keys()
    assert 0 < initial < portable * 0.4


def test_payload_is_inert_and_unrecognized_frame_sources_are_rejected(replay):
    key = "examples/click-link.html"
    source = (DOCS / key).read_bytes()
    data = unpack(source, replay.RECORD)
    marker = "</script><script>marker()</script>"
    data["run"]["goal"] = marker
    prefix, _, tail = source.partition(replay.RECORD)
    rest = b"</script>" + tail.partition(b"</script>")[2]

    def document():
        return prefix + replay.RECORD + replay.embedded_evidence(data).encode() + rest

    files = {key: document(), "unrelated.html": b"unchanged"}
    replay.hosted_replays(files)
    assert files["unrelated.html"] == b"unchanged"
    assert marker.encode() not in files[key]
    assert unpack(files[key], replay.RECORD)["run"]["goal"] == marker
    for invalid in ("../../local.jpg", "https://blocked.invalid/image.jpg", 32):
        data["steps"][0]["frame"] = invalid
        with pytest.raises(ValueError, match="JPEG"):
            replay.hosted_replays({key: document()})
    with pytest.raises(ValueError, match="回放或脚本策略"):
        replay.hosted_replays({key: b"unknown"})
