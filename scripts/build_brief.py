"""Render a one-page project brief directly from reviewed artifacts and measured runs."""

from __future__ import annotations

import argparse
import asyncio
import base64
import csv
import hashlib
import re
import sys
from pathlib import Path

import build_changes_demo
import build_form_demo
import recovery_study
from build_tour import DEMOS, SOURCE, recording, verify_narrative
from multikey_review import review
from playwright.async_api import async_playwright
from reproduce import ROOT, read_report
from table_lookup_study import Study, verify

from webpilot.eval.report import Summary
from webpilot.models import Mode, Policy

REPORTS = ROOT / "reports"
SITE = "https://ddkk0759-ops.github.io/WebPilot/"
REPO = "https://github.com/ddkk0759-ops/WebPilot"
COLUMNS = ("初版通过", "改进版通过", "平均步数", "平均用时", "平均 Token")


def evidence() -> None:
    with (REPORTS / "memory/probes.csv").open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r["extra_pages"] == "4"]
    for strategy, kept in (("actual", "1"), ("recent", "0")):
        subset = [r for r in rows if r["strategy"] == strategy]
        if len(subset) != 6 or any(r["retained"] != kept for r in subset):
            raise ValueError("记忆实验结果与简介不符")
    recovery = [
        recovery_study.Record.model_validate_json(line)
        for line in (REPORTS / "recovery/runs.jsonl").read_bytes().splitlines()
    ]
    recovery_study.validate(recovery)
    if (
        len(recovery) != 42
        or sum(r.disturbances for r in recovery if r.fault in {"twins", "persistent"}) != 15
        or any(r.ambiguous_clicks for r in recovery)
    ):
        raise ValueError("故障实验结果与简介不符")


def comparison() -> tuple[str, Summary, Summary]:
    rows = []
    results: dict[tuple[str, Mode], Summary] = {}
    for suite, name in (("lab", "动态商城"), ("miniwob", "MiniWoB++")):
        first = read_report(REPORTS / (suite + "-model"))
        second = read_report(REPORTS / (suite + "-optimized"))
        exp = first.manifest.experiment
        if (
            second.manifest.experiment != exp
            or first.manifest.fingerprint == second.manifest.fingerprint
            or exp.policy != Policy.MODEL
            or exp.suite != suite
            or len(exp.cases) != 8
            or len(exp.seeds) != 3
            or any(
                r.manifest.runtime.get("model") != "qwen3-vl-4b"
                or r.manifest.runtime.get("backend") != "local"
                for r in (first, second)
            )
            or [(t.key, t.result.goal) for t in first.trials]
            != [(t.key, t.result.goal) for t in second.trials]
        ):
            raise ValueError(f"简介对照实验条件不符 {suite}")
        for mode, label in ((Mode.AUTO, "按需读图"), (Mode.FUSION, "每步读图")):
            before = next(s for s in first.summaries if s.mode == mode)
            after = next(s for s in second.summaries if s.mode == mode)
            if before.estimated or after.estimated or before.total != 24 or after.total != 24:
                raise ValueError("请核对模型计量和任务数量")
            results[suite, mode] = after
            stats = (
                f"{before.passed}/{before.total}",
                f"{after.passed}/{after.total}",
                f"{after.mean_steps:.2f}",
                f"{after.mean_ms / 1000:.2f} 秒",
                f"{after.mean_tokens:,.0f}",
            )
            cells = "".join(
                f'<td data-label="{field}">{value}</td>'
                for field, value in zip(COLUMNS, stats, strict=True)
            )
            rows.append(f'<tr><th scope="row">{name} · {label}</th>{cells}</tr>')
    return "\n".join(rows), results["lab", Mode.AUTO], results["lab", Mode.FUSION]


def current_results() -> dict[str, str]:
    forms = build_form_demo.study("holdout")["scores"]
    before, after = forms["original"]["all"], forms["paired"]["all"]
    dynamic = build_changes_demo.study()["summary"]["model"]
    old, new = dynamic["original"], dynamic["bounded"]
    lookup = review("holdout")
    original, paired = lookup["original"], lookup["paired"]
    data = Study.model_validate_json((REPORTS / "table-v10/observations.json").read_bytes())
    cells = verify(data)
    if (
        after["total"] != before["total"]
        or new["lost"] != old["lost"]
        or new["ready"] != old["ready"]
        or len(original["pages"]) != len(paired["pages"])
        or paired["tokens"] >= original["tokens"]
        or after["tokens"] >= before["tokens"]
    ):
        raise ValueError("请重新核对分组、分母和成本结论")
    return {
        "FORMOLD": str(before["passed"]),
        "FORMNEW": str(after["passed"]),
        "FORMN": str(after["total"]),
        "FORMSAVED": f"{1 - after['tokens'] / before['tokens']:.1%}",
        "LOST": str(new["lost"]),
        "RISKOLD": str(old["unsafe"]),
        "RISKNEW": str(new["unsafe"]),
        "READY": str(new["ready"]),
        "FIXOLD": str(old["passed"]),
        "FIXNEW": str(new["passed"]),
        "TABLES": str(len(paired["pages"])),
        "FULLOLD": str(original["complete_pages"]),
        "FULLNEW": str(paired["complete_pages"]),
        "SAVED": f"{1 - paired['tokens'] / original['tokens']:.1%}",
        "HIGHER": str(lookup["higher_total_tokens"]),
        "SOLVED": str(cells["exact"]),
        "MISSING": str(cells["missing"] + cells["absent"]),
        "ASKED": str(cells["suggested"]),
        "AMBIGUOUS": str(cells["missing"]),
    }


def build() -> str:
    evidence()
    rows, auto, fusion = comparison()
    view, steps = recording(DEMOS / "color.html")
    verify_narrative("color", view, steps)
    scene = steps[1]
    obs = scene.observation
    target = obs.element(11)
    if not scene.frame or not target or not target.box:
        raise ValueError("缺少真实截图或控件位置")
    box = target.box
    highlight = (
        f"left:{100 * (box.x - 9) / obs.width:.3f}%;top:{100 * (box.y - 9) / obs.height:.3f}%;"
        f"width:{100 * (box.width + 18) / obs.width:.3f}%;"
        f"height:{100 * (box.height + 18) / obs.height:.3f}%"
    )
    ratio = auto.mean_tokens / fusion.mean_tokens
    if not 0 < ratio < 1 or auto.images >= fusion.images:
        raise ValueError("需要根据测量结果重新检查结论")
    logo = (ROOT / "src/webpilot/web/static/mark.svg").read_bytes()
    qr = (SOURCE / "brief-qr.svg").read_bytes()
    # A vector QR for the public tour. Keep printing and offline builds free of
    # optional libraries. Validate this asset before linking it from the PDF.
    if (
        hashlib.sha256(qr).hexdigest()
        != "f0ea6c2fe2b68431ed9d771288692ad6e9d50d7b22c265d0ed0ce398f5042092"
        or f"<title>{SITE}</title>".encode() not in qr
    ):
        raise ValueError("请核对简介二维码与导览网址")
    fields = {
        **current_results(),
        "LOGO": "data:image/svg+xml;base64," + base64.b64encode(logo).decode(),
        "QR": "data:image/svg+xml;base64," + base64.b64encode(qr).decode(),
        "FRAME": scene.frame,
        "BOX": highlight,
        "COLUMNS": "".join(f'<th scope="col">{field}</th>' for field in COLUMNS),
        "ROWS": rows,
        "DELTA": f"{1 - ratio:.1%}",
        "BASE": f"{fusion.mean_tokens:,.0f}",
        "WIDTH": f"{ratio:.3%}",
        "AUTO": f"{auto.mean_tokens:,.0f}",
        "IMAGES": str(fusion.images),
        "ROUTED": str(auto.images),
    }
    template = (SOURCE / "brief.html").read_text(encoding="utf-8")
    if set(re.findall(r"%%([A-Z]+)%%", template)) != set(fields):
        raise ValueError("项目简介模板字段不匹配")
    return re.sub(r"%%([A-Z]+)%%", lambda match: fields[match[1]], template)


def verify_pdf(pdf: bytes, html: str) -> None:
    """Catch missing or stale links in this Chromium printout, not arbitrary PDFs."""
    if not pdf.startswith(b"%PDF-") or len(re.findall(rb"/Type\s*/Page\b", pdf)) != 1:
        raise ValueError("简介必须为单页 Chromium PDF")
    targets = {x.decode("ascii") for x in re.findall(rb"/URI\s*\(([^)]+)\)", pdf)}
    # The screen-only footer additionally points at the local gallery.
    visible = html.partition('<span class="screen">')[0]
    expected = {SITE + href for href in re.findall(r'<a [^>]*?href="([^"]+)"', visible)}
    if not expected or targets != expected | {REPO}:
        raise ValueError("PDF 的公开链接与项目简介不符")


async def print_pdf(html: str) -> bytes:
    async with async_playwright() as driver:
        browser = await driver.chromium.launch()
        try:
            page = await browser.new_page(offline=True)
            await page.emulate_media(media="print")
            await page.set_content(html)
            # Screen links stay relative in the portable ZIP. In the standalone
            # PDF resolve them explicitly, so a saved copy never points at file://.
            await page.locator("a").evaluate_all(
                """(links, args) => {
                    for (const a of links) {
                        if (a.hasAttribute('data-repository')) a.href = args.repo;
                        else {
                            const url = new URL(a.getAttribute('href'), args.site);
                            if (!url.href.startsWith(args.site)) throw Error('意外的外部地址');
                            a.href = url.href;
                        }
                    }
                }""",
                {"repo": REPO, "site": SITE},
            )
            await page.evaluate(
                "async () => { await document.fonts.ready; "
                "await Promise.all([...document.images].map(img=>img.decode())); }"
            )
            height = await page.locator("main").evaluate("e => e.getBoundingClientRect().height")
            if height > 1122:
                raise ValueError(f"页面过高 {height:.1f}px，请核对字体与模板")
            pdf = await page.pdf(format="A4", prefer_css_page_size=True, print_background=True)
            verify_pdf(pdf, html)
            return pdf
        finally:
            await browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, help="生成 HTML，建议放在 docs 目录中")
    parser.add_argument("--pdf", type=Path, help="使用本机 Chromium 生成 A4 PDF")
    args = parser.parse_args()
    targets = [p for p in [args.html, args.pdf] if p]
    if not targets or len(set(targets)) != len(targets) or any(p.exists() for p in targets):
        parser.error("请为每种需要的格式指定独立的新文件路径")
    try:
        html = build()
        pdf = asyncio.run(print_pdf(html)) if args.pdf else None
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(pdf if target == args.pdf and pdf else html.encode())
            print("已生成", target)
        return 0
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
