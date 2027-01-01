"""Self-contained offline HTML and machine-readable ZIP exports."""

from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Literal

from webpilot.eval.report import Report
from webpilot.lab.scenarios import SCENARIOS
from webpilot.models import Step
from webpilot.storage import Journal, RunView

STATIC = Path(__file__).with_name("static")
REPORT_NAME = r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}$"


def _data(media_type: str, data: bytes) -> str:
    return "data:" + media_type + ";base64," + base64.b64encode(data).decode("ascii")


@lru_cache(maxsize=2)
def _shell(kind: str) -> str:
    # Keep one replay renderer for the workbench and file://. Resolve its small,
    # acyclic bundle to data URLs so no server or package manager is needed.
    modules: dict[str, str] = {}
    sources: tuple[str, ...]
    if kind == "reports":
        sources = ("ui", "pairing", "diagnostics", "thresholds", "reports", "offline_reports")
        title = "离线评测报告"
    else:
        sources = ("ui", "stage", "inspector", "run", "offline")
        title = "离线回放"
    for name in sources:
        code = (STATIC / f"{name}.js").read_text(encoding="utf-8")
        for imported, source in modules.items():
            code = code.replace(f'from "./{imported}.js"', f'from "{source}"')
        if 'from "./' in code:
            raise RuntimeError("离线回放存在未打包的脚本依赖")
        modules[name] = _data("text/javascript", code.encode())
    style = (STATIC / "style.css").read_text(encoding="utf-8")
    logo = _data("image/svg+xml", (STATIC / "mark.svg").read_bytes())
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src data:;
    style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; connect-src 'none'">
  <title>WebPilot · {title}</title>
  <link rel="icon" href="{logo}">
  <style>{style}</style>
</head>
<body>
  <header class="topbar"><div class="wrap bar-inner">
    <div class="brand"><img src="{logo}" width="34" height="34" alt="">WebPilot</div>
    <span class="muted" id="created"></span>
  </div></header>
  <main class="wrap" id="main" tabindex="-1">
    <p class="center-state">请在启用 JavaScript 的浏览器中打开此离线文件。</p>
  </main>
  <div class="toasts" id="toasts" role="status"></div>
  <dialog id="modal" aria-labelledby="modal-title"></dialog>
  <script type="application/json" id="record">__REPLAY_RECORD__</script>
  <script type="module" src="{modules[sources[-1]]}"></script>
</body>
</html>"""


def offline_html(view: RunView, steps: list[Step]) -> bytes:
    encoded = []
    for step in steps:
        data = step.model_dump(mode="json")
        preview = step.observation.preview
        data["frame"] = _data("image/jpeg", preview) if preview else None
        encoded.append(data)
    document = {"run": view.model_dump(mode="json"), "steps": encoded}
    return _render(document, "trace")


def report_html(reports: Mapping[str, Report]) -> bytes:
    """Ship only validated report rows. Rebuild CSV without reading adjacent files."""
    if not reports or not all(re.fullmatch(REPORT_NAME, name) for name in reports):
        raise ValueError("请选择一份或多份报告，目录名只使用字母、数字、下划线或连字符")
    data = {
        "scenarios": [scenario.model_dump(mode="json") for scenario in SCENARIOS.values()],
        "archive": [
            {"id": key, "report": report.model_dump(mode="json"), "csv": report.csv_text()}
            for key, report in reports.items()
        ],
    }
    return _render(data, "reports")


def _render(document: object, kind: str) -> bytes:
    payload = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
    # Do not let a string in a captured page escape the non-executable JSON block.
    payload = payload.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    return _shell(kind).replace("__REPLAY_RECORD__", payload).encode("utf-8")


def zip_trace(view: RunView, steps: list[Step]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("run.json", view.model_dump_json(indent=2))
        lines = []
        for step in steps:
            preview = step.observation.preview
            name = f"frames/{step.index:03}.jpg" if preview else None
            if name and preview:
                bundle.writestr(name, preview, compress_type=zipfile.ZIP_STORED)
            lines.append(step.model_copy(update={"frame": name}).model_dump_json())
        bundle.writestr("trace.jsonl", "\n".join(lines) + ("\n" if lines else ""))
    return output.getvalue()


def export(journal: Journal, uid: str, kind: Literal["html", "zip", "summary"]) -> bytes:
    if kind == "summary":
        from webpilot.web.summary import summary_html

        return summary_html(*journal.archive(uid, include_frames=False))
    if kind not in ("html", "zip"):
        raise ValueError("不支持的导出类型")
    view, steps = journal.archive(uid)
    return offline_html(view, steps) if kind == "html" else zip_trace(view, steps)
