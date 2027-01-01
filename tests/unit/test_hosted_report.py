"""GitHub Pages is a different transport for the same archived evidence."""

import base64
import hashlib
import importlib
import json
import re
from pathlib import Path

import pytest

from webpilot.web.reliability import script_hash

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def report(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return importlib.import_module("hosted_report")


def test_replacing_references_with_their_bytes_reconstructs_every_record(report):
    source = (ROOT / "docs/reliability.html").read_bytes()
    portable = source.replace(b"<body>", b"<body data-demo>", 1)
    files = report.hosted_report(portable)
    hosted = files.pop("reliability.html")
    assert hosted.partition(report.EVIDENCE)[0].count(b"data-hosted") == 1
    inline = portable.split(report.EVIDENCE)[1].partition(b"</script>")[0]
    encoded = hosted.split(report.EVIDENCE)[1].partition(b"</script>")[0]
    assert set(re.findall(rb"frames/[0-9a-f]{64}\.(?:jpg|png)", encoded)) == {
        key.encode() for key in files
    }
    for key, data in files.items():
        assert hashlib.sha256(data).hexdigest() == Path(key).stem
        assert base64.b64encode(data) not in encoded
    recovered = re.sub(
        rb"frames/[0-9a-f]{64}\.(?:jpg|png)",
        lambda match: base64.b64encode(files[match.group().decode()]),
        encoded,
    )
    assert json.loads(recovered) == json.loads(inline)
    code = hosted.rpartition(b"<script>")[2].partition(b"</script>")[0]
    assert code == portable.rpartition(b"<script>")[2].partition(b"</script>")[0]
    assert script_hash(code).encode() in hosted


def test_image_keys_and_raw_page_text_cannot_change_output_paths_or_script_boundaries(report):
    data = {
        "images": {"../../escape": "/9j/2Q==", "copy": "/9j/2Q=="},
        "rows": {"scenes": {}},
        "rowRetests": {},
        "phrasing": {},
        "observed": "</script><script>marker()</script>\u2028&",
    }
    page = (
        b'<meta content="img-src data:;"><body data-demo>'
        + report.EVIDENCE
        + report.embedded_evidence(data).encode()
        + b"</script></body>"
    )
    files = report.hosted_report(page)
    output = files.pop("reliability.html")
    assert len(files) == 1
    assert re.fullmatch("frames/[0-9a-f]{64}[.]jpg", next(iter(files)))
    assert b"<script>marker()" not in output and output.count(b"</script>") == 1
    with pytest.raises(ValueError, match="截图格式"):
        report.hosted_report(page.replace(b"/9j/2Q==", b"SGVsbG8="))
    with pytest.raises(ValueError, match="离线实验页"):
        report.hosted_report(output)
