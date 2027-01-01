"""Split screenshots out of the verified offline experiment page for GitHub Pages."""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Literal

from field_report import Data, embedded_evidence

EVIDENCE = b'<script id="evidence" type="application/json">'


def store_frame(
    files: dict[str, bytes], encoded: str, suffix: Literal["jpg", "png"] = "jpg"
) -> str:
    blob = base64.b64decode(encoded, validate=True)
    if suffix == "jpg":
        valid = blob.startswith(b"\xff\xd8\xff") and blob.endswith(b"\xff\xd9")
    else:
        valid = blob.startswith(b"\x89PNG\r\n\x1a\n") and blob.endswith(b"IEND\xaeB`\x82")
    if not valid:
        raise ValueError("实验截图格式与记录不一致")
    # Asset names derive solely from the bytes, even for repeated images across studies.
    name = f"frames/{hashlib.sha256(blob).hexdigest()}.{suffix}"
    files[name] = blob
    return name


def externalize_frames(data: Data) -> dict[str, bytes]:
    """Change only known screenshot fields, never URLs or free text from an observation."""
    files: dict[str, bytes] = {}
    images = data["images"]
    for key, encoded in images.items():
        images[key] = store_frame(files, encoded)
    for study in (data["rows"], *data["rowRetests"].values()):
        for row in study["scenes"].values():
            row["image"] = store_frame(files, row["image"])
    for scene in data["phrasing"].values():
        scene["image"] = store_frame(files, scene["image"], "png")
    return files


def hosted_report(page: bytes) -> dict[str, bytes]:
    """Keep scripts and their CSP hash unchanged. Grant only same-origin image access."""
    prefix, marker, tail = page.partition(EVIDENCE)
    payload, end, rest = tail.partition(b"</script>")
    if (
        not marker
        or not end
        or prefix.count(b"<body data-demo>") != 1
        or prefix.count(b"img-src data:;") != 1
    ):
        raise ValueError("缺少已核对的离线实验页或截图策略")
    data = json.loads(payload)
    files = externalize_frames(data)
    header = prefix.replace(b"<body data-demo>", b"<body data-demo data-hosted>")
    header = header.replace(b"img-src data:;", b"img-src 'self' data:;")
    files["reliability.html"] = header + marker + embedded_evidence(data).encode() + end + rest
    return files
