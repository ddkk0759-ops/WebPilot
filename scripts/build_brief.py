"""Render a one-page project brief directly from reviewed artifacts and measured runs."""

from __future__ import annotations

import argparse
import asyncio
import base64
import csv
import re
import sys
from pathlib import Path

import recovery_study
from build_tour import DEMOS, SOURCE, recording, verify_narrative
from playwright.async_api import async_playwright
from reproduce import ROOT, read_report

from webpilot.eval.report import Summary
from webpilot.models import Mode, Policy

REPORTS = ROOT / "reports"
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
    fields = {
        "LOGO": "data:image/svg+xml;base64," + base64.b64encode(logo).decode(),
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


async def print_pdf(html: str) -> bytes:
    async with async_playwright() as driver:
        browser = await driver.chromium.launch()
        try:
            page = await browser.new_page(offline=True)
            await page.emulate_media(media="print")
            await page.set_content(html)
            await page.evaluate(
                "async () => { await document.fonts.ready; "
                "await Promise.all([...document.images].map(img=>img.decode())); }"
            )
            height = await page.locator("main").evaluate("e => e.getBoundingClientRect().height")
            if height > 1122:
                raise ValueError(f"页面过高 {height:.1f}px，请核对字体与模板")
            return await page.pdf(format="A4", prefer_css_page_size=True, print_background=True)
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
