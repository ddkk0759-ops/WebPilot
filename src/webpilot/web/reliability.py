"""Expose only the bundled, byte-verified experiment page in the local workbench."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STAMP = Path(__file__).with_name("reliability.sha256")
MAX_BYTES = 16 * 1024 * 1024


def script_hash(script: bytes) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode("ascii")


@dataclass(frozen=True)
class ExperimentPage:
    content: bytes
    script: str


def bundled_page(reports: Path) -> ExperimentPage | None:
    """Never execute HTML supplied through a custom report directory.

    The source distribution includes the evidence alongside the editable package.
    A standalone wheel or an incomplete checkout simply omits this optional link.
    """
    page = ROOT / "docs" / "reliability.html"
    try:
        if reports.resolve() != ROOT / "reports" or page.resolve() != page:
            return None
        if not page.is_file() or page.stat().st_size > MAX_BYTES:
            return None
        with page.open("rb") as stream:
            content = stream.read(MAX_BYTES + 1)
        if (
            len(content) > MAX_BYTES
            or hashlib.sha256(content).hexdigest() != STAMP.read_text().strip()
        ):
            return None
    except (OSError, UnicodeError, RuntimeError):
        return None
    # Authorize the single bundled script. Keep the same offline file usable without
    # enabling arbitrary inline JavaScript or loading any other origin on localhost.
    _, opening, remainder = content.rpartition(b"<script>")
    code, closing, _ = remainder.partition(b"</script>")
    if not opening or not closing or not code:
        return None
    return ExperimentPage(content, script_hash(code))
