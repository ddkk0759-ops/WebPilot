"""Compare archived verdicts on identical receipts. No in-browser scoring."""

from __future__ import annotations

import base64
import hashlib
import re
from difflib import SequenceMatcher
from html import escape
from pathlib import Path
from typing import Any

import audit_answers
from reproduce import ROOT

from webpilot.lab.scenarios import SCENARIOS

SOURCE = ROOT / "scripts/showcase"


def highlights(reference: str, answer: str) -> str:
    """Mark insertions and substitutions without changing the submitted text."""
    parts = []
    for tag, _, _, start, stop in SequenceMatcher(None, reference, answer).get_opcodes():
        fragment = escape(answer[start:stop])
        if tag == "equal":
            parts.append(fragment)
        elif fragment:
            parts.append(f"<mark>{fragment}</mark>")
    return "".join(parts)


def score(proof: dict[str, Any], version: int) -> str:
    yes = [r["accepted"] for r in proof["controls"] if r["expected"]]
    no = [r["accepted"] for r in proof["controls"] if not r["expected"]]
    return (
        f"<div><strong>V{version}</strong>"
        f"<span>正例接受 <b>{sum(yes)}/{len(yes)}</b></span>"
        f"<span>反例误收 <b>{sum(no)}/{len(no)}</b></span></div>"
    )


def row(reference: str, probe: dict[str, Any], verdicts: list[bool]) -> str:
    expected = probe["expected"]
    target = "应接受" if expected else "应拒绝"
    changed = "same" if len(set(verdicts)) == 1 else "changed"
    cells = []
    for i, accepted in enumerate(verdicts, 1):
        if accepted == expected:
            result, tone = ("接受" if accepted else "拒绝"), "right"
        else:
            result, tone = ("误收" if accepted else "误拒"), "wrong"
        cells.append(f'<td><span class="mobile">V{i}</span><b class="{tone}">{result}</b></td>')
    return (
        f'<tr class="{changed}"><th scope="row">'
        f"<span>{escape(probe['name'])} · {target}</span>"
        f"{highlights(reference, probe['answer'])}</th>{''.join(cells)}</tr>"
    )


def panel(receipt: audit_answers.Receipt, probes: list[str], labels: str) -> str:
    name = escape(SCENARIOS[receipt.case].title)
    return f"""<section data-case="{escape(receipt.case)}" aria-labelledby="title-{receipt.case}">
    <div class="info">
      <div><h2 id="title-{receipt.case}">{name} <small>种子 {receipt.seed}</small></h2>
      <p>{escape(receipt.goal)}</p></div>
      <div><h3>规则策略给出的参考回答</h3>
      <p>{escape(receipt.reference)}</p></div>
    </div>
    <details><summary>核对浏览器回执与访问记录</summary>
      <div class="receipt">
        <div><h3>最终页面 · {escape(receipt.path)}</h3><pre>{escape(receipt.visible)}</pre></div>
        <div><h3>访问过的路径</h3><pre>{escape(chr(10).join(receipt.visited))}</pre>
        <h3>最终业务状态</h3><pre>{escape(state_text(receipt))}</pre></div>
      </div>
    </details>
    <table aria-label="{name}的回答判定">
      <thead><tr><th scope="col">对照回答</th>{labels}</tr></thead>
      <tbody>{"".join(probes)}</tbody>
    </table>
    </section>"""


def state_text(receipt: audit_answers.Receipt) -> str:
    import json

    return json.dumps(receipt.state, indent=2, ensure_ascii=False)


def build(proofs: list[dict[str, Any]], files: list[Path]) -> bytes:
    receipts = audit_answers.load(files)
    groups: dict[tuple[str, int], list[str]] = {}
    for controls in zip(*(proof["controls"] for proof in proofs), strict=True):
        probe = controls[0]
        key = probe["case"], probe["seed"]
        # Inputs are also checked against the canonical, regenerated evidence bundle.
        for current in controls:
            if any(
                current[k] != probe[k] for k in ("case", "seed", "name", "answer", "expected")
            ) or not isinstance(current["accepted"], bool):
                raise ValueError("核验器对照题或判定格式不一致")
        verdicts = [current["accepted"] for current in controls]
        groups.setdefault(key, []).append(row(receipts[key].reference, probe, verdicts))

    if not groups or len(groups) != len({case for case, _ in groups}):
        raise ValueError("每种任务应当只有一组回答对照")
    labels = "".join(f'<th scope="col">V{i}</th>' for i in range(1, len(proofs) + 1))
    panels, choices = [], []
    for key, examples in sorted(groups.items(), key=lambda pair: pair[0][0] != "lantern"):
        case = key[0]
        choices.append(
            f'<button type="button" data-for="{escape(case)}">{escape(SCENARIOS[case].title)}</button>'
        )
        panels.append(panel(receipts[key], examples, labels))
    script = (SOURCE / "verification.js").read_text(encoding="utf-8")
    logo = (ROOT / "src/webpilot/web/static/mark.svg").read_bytes()
    fields = {
        "BRAND": "data:image/svg+xml;base64," + base64.b64encode(logo).decode(),
        "CSS": (SOURCE / "verification.css").read_text(encoding="utf-8"),
        "DIGEST": base64.b64encode(hashlib.sha256(script.encode()).digest()).decode(),
        "SCRIPT": script,
        "CASES": str(len(groups)),
        "COUNT": str(len(proofs[0]["controls"])),
        "SCORES": "".join(score(proof, i) for i, proof in enumerate(proofs, 1)),
        "CHOICES": "".join(choices),
        "PANELS": "".join(panels),
    }
    template = (SOURCE / "verification.html").read_text(encoding="utf-8")
    if set(re.findall(r"%%([A-Z]+)%%", template)) != set(fields):
        raise ValueError("回答复查模板字段不一致")
    return re.sub(r"%%([A-Z]+)%%", lambda match: fields[match[1]], template).encode()
