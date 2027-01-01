"""Render self-contained experiment pages with escaped records and a hashed script."""

from __future__ import annotations

import base64
import re
from html import escape
from pathlib import Path
from typing import Any, Literal

from field_report import embedded_evidence

from webpilot.web.reliability import script_hash

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "scripts" / "showcase"
MARK = ROOT / "src" / "webpilot" / "web" / "static" / "mark.svg"


def render_experiment(
    name: Literal["grid", "forms", "changes", "lookup"], data: dict[str, Any]
) -> str:
    script = (SOURCE / f"{name}.js").read_text("utf-8")
    if "</script" in script.lower():
        raise ValueError("不可内嵌的脚本")
    shell = (SOURCE / f"{name}.html").read_text("utf-8")
    pieces = {
        "MARK": "data:image/svg+xml;base64," + base64.b64encode(MARK.read_bytes()).decode("ascii"),
        "HASH": script_hash(script.encode()),
        "CSS": (SOURCE / f"{name}.css").read_text("utf-8"),
        "SCRIPT": script,
        "DATA": embedded_evidence(data),
    }
    if name == "forms":
        notice = MARK.parent / "previews" / "MiniWoB-LICENSE.txt"
        pieces["LICENSE"] = escape(notice.read_text("utf-8"))
    if set(re.findall(r"%%([A-Z]+)%%", shell)) != set(pieces):
        raise ValueError("模板字段与实验不一致")
    return re.sub(r"%%([A-Z]+)%%", lambda match: pieces[match[1]], shell)
