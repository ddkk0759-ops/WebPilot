"""Publish the existing offline renderers without repeating every imported module."""

from __future__ import annotations

import base64
import hashlib
import json
import re

from field_report import embedded_evidence
from hosted_report import store_frame

from webpilot.web.reliability import script_hash

RECORD = b'<script type="application/json" id="record">'
MODULE = b'<script type="module" src="data:text/javascript;base64,'
IMPORT = re.compile(rb'from "data:text/javascript;base64,([A-Za-z0-9+/=]+)"')
JPEG = "data:image/jpeg;base64,"
LOADING = "请在启用 JavaScript 的浏览器中打开此离线文件。".encode()


def _modules(encoded: bytes) -> tuple[bytes, bytes]:
    """Invert the nested data URLs emitted by web.replay._shell. No external scripts."""
    imports: dict[str, str] = {}

    def rewrite(match: re.Match[bytes]) -> bytes:
        specifier = "webpilot-" + hashlib.sha256(match[1]).hexdigest()
        if specifier not in imports:
            imports[specifier] = "data:text/javascript;base64," + encode(match[1]).decode("ascii")
        return b'from "' + specifier.encode("ascii") + b'"'

    def encode(source: bytes) -> bytes:
        body = base64.b64decode(source, validate=True)
        return base64.b64encode(IMPORT.sub(rewrite, body))

    entry = encode(encoded)
    if not imports:
        raise ValueError("找不到回放脚本依赖")
    return json.dumps({"imports": imports}, separators=(",", ":")).encode("ascii"), entry


def _publish(page: bytes, frames: dict[str, bytes], *, trace: bool) -> bytes:
    header, record, body = page.partition(RECORD)
    payload, end, scripts = body.partition(b"</script>")
    space, marker, source = scripts.partition(MODULE)
    code, quote, rest = source.partition(b'"')
    if (
        not record
        or not end
        or not marker
        or not quote
        or header.count(b"script-src data:;") != 1
        or header.count(b"img-src data:;") != 1
    ):
        raise ValueError("缺少已核对的离线回放或脚本策略")

    # Only steps[].frame is an asset. Values from page text never become file names.
    if trace:
        document = json.loads(payload)
        for step in document["steps"]:
            frame = step["frame"]
            if frame is not None:
                if not isinstance(frame, str) or not frame.startswith(JPEG):
                    raise ValueError("回放截图必须是内嵌的 JPEG")
                step["frame"] = "../" + store_frame(frames, frame[len(JPEG) :])
        payload = embedded_evidence(document).encode()
        header = header.replace(b"img-src data:;", b"img-src 'self' data:;")

    mapping, entry = _modules(code)
    policy = b"script-src data: '" + script_hash(mapping).encode("ascii") + b"';"
    header = header.replace(b"script-src data:;", policy)
    root = "../" if trace else "./"
    brand = f'<a class="brand" href="{root}" aria-label="返回 WebPilot 在线导览">'
    header = header.replace(b'<div class="brand">', brand.encode(), 1).replace(
        b"WebPilot</div>", b"WebPilot</a>", 1
    )
    loading = (
        "正在读取任务记录…<br>如果长时间没有显示，请用新版浏览器打开，或"
        f'<a href="{root}WebPilot-demo.zip" download>下载离线演示</a>。'
    )
    header = header.replace(LOADING, loading.encode())
    block = b'<script type="importmap">' + mapping + b"</script>"
    return header + record + payload + end + space + block + marker + entry + quote + rest


def hosted_replays(files: dict[str, bytes]) -> None:
    """Only convert selected examples and reports from build_gallery.demo_files."""
    frames: dict[str, bytes] = {}
    for path, page in files.items():
        trace = path.startswith(("examples/", "demos/")) and path.endswith(".html")
        if trace or path in {"report.html", "receipts.html"}:
            files[path] = _publish(page, frames, trace=trace)
    files.update(frames)
