"""Generate the offline episode gallery, a portable demo ZIP or a static web directory."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import re
import stat
import sys
import zipfile
from dataclasses import dataclass
from html import escape
from pathlib import Path

from build_brief import verify_pdf
from build_tour import DEMOS, SOURCE, recording
from build_tour import build as build_tour
from check_showcase import verify as verify_showcase
from hosted_replay import hosted_replays
from hosted_report import hosted_report
from reproduce import ROOT

from webpilot.models import Mode, Policy, Status
from webpilot.web.reliability import bundled_page

DOCS = ROOT / "docs"


@dataclass(frozen=True)
class Episode:
    key: str
    title: str
    focus: str
    frame: int


# Explicit names only. Never walk the run journal, model files or user exports.
EPISODES = (
    Episode(
        "color", "凭色样选橙色帐篷", "观察何时将带编号的截图传给模型，以及下一步如何回读颜色。", 2
    ),
    Episode(
        "coupon", "跨标签页使用优惠码", "检查会员指南被移出最近五步后，优惠码如何留在上下文里。", 2
    ),
    Episode(
        "booking", "首选场次满员后改约", "对照周六被拒和改约周日的回执，核对场次与预约人数。", 6
    ),
    Episode(
        "library",
        "在同名书里查找索书号",
        "检索书目、区分作者，再打开指定分馆的馆藏。复用同一套规划器。",
        3,
    ),
    Episode("miniwob", "逐项勾选后提交", "英文指令由环境生成。检查每一步的勾选状态和最终奖励。", 5),
    Episode(
        "recovery",
        "订单查询故障演练",
        "在真实页面注入遮挡与节点替换，用规则策略演练超时、重定位与循环拦截。",
        4,
    ),
    Episode(
        "vision",
        "只给模型带编号的截图",
        "与按需截图的帐篷任务对照，检查文字线索与图像输入的变化。",
        2,
    ),
    Episode(
        "ax-link", "为什么点不到链接", "只提供可访问性语义。查看链接文本是否获得了可点击的编号。", 1
    ),
    Episode(
        "custom",
        "把三件水壶放进购物袋",
        "直接输入自然语言目标，核对数量和小计。没有指定预设任务编号。",
        -1,
    ),
)
MODES = {
    Mode.AUTO: "按需截图",
    Mode.DOM: "DOM",
    Mode.AX: "可访问性树",
    Mode.FUSION: "每步融合",
    Mode.VISION: "纯视觉",
}


def published() -> list[Episode]:
    return [ep for ep in EPISODES if (DEMOS / f"{ep.key}.html").is_file()]


def card(ep: Episode) -> str:
    view, steps = recording(DEMOS / f"{ep.key}.html", allow_failure=True)
    if not steps or not view.result:
        raise ValueError(f"没有可回放的浏览器观察 {ep.key}")
    selected = steps[-1 if ep.frame < 0 else min(len(steps), ep.frame) - 1]
    success = view.status == Status.SUCCEEDED
    req = view.request
    policy = "模型" if req.policy == Policy.MODEL else "规则演练"
    gym = view.result.engine == "browsergym"
    if req.start_url and req.start_url != "https://library.webpilot.test/":
        raise ValueError("只允许归档配套的离线环境")
    place = "BrowserGym" if gym else "图书馆" if req.start_url else "商城"
    categories = ["all", "model" if req.policy == Policy.MODEL else "local"]
    if view.metrics.replans:
        categories.append("replan")
    if view.metrics.usage.images:
        categories.append("image")
    if not success:
        categories.append("failed")
    preview = f'<img src="{selected.frame}" alt="">'
    if gym:
        preview = (
            f'<div class="mini">{preview}</div><div class="english" lang="en">'
            f"<span>MiniWoB++</span>{escape(view.request.goal)}</div>"
        )
    usage = view.metrics.usage
    metric = (
        f"输入 {usage.images} 张图 · {usage.tokens:,} Token"
        if req.policy == Policy.MODEL
        else f"{view.metrics.replans} 次重规划 · 未调用模型"
    )
    return f"""<a class="card" data-groups="{" ".join(categories)}" href="demos/{ep.key}.html">
      <div class="frame{" gym" if gym else ""}">{preview}
        <div class="number">第 {selected.index} 步 / 共 {len(steps)} 步</div>
      </div>
      <div class="copy">
        <div class="subtitle">{place}　·　{policy}　·　{MODES[req.mode]}</div>
        <h2>{escape(ep.title)} <span aria-hidden="true">↗</span></h2>
        <p>{escape(ep.focus)}</p>
        <div class="stats"><span>{metric}</span>
          <b class="{"ok" if success else "failed"}">{"已验收" if success else "未通过"}</b>
        </div>
      </div>
    </a>"""


def build() -> str:
    items = published()
    if not items:
        raise ValueError("未发现配套任务回放")
    script = (SOURCE / "gallery.js").read_text(encoding="utf-8")
    logo = (ROOT / "src/webpilot/web/static/mark.svg").read_bytes()
    fields = {
        "BRAND": "data:image/svg+xml;base64," + base64.b64encode(logo).decode(),
        "CSS": (SOURCE / "gallery.css").read_text(encoding="utf-8"),
        "DIGEST": base64.b64encode(hashlib.sha256(script.encode()).digest()).decode(),
        "SCRIPT": script,
        "CARDS": "\n".join(card(ep) for ep in items),
        "COUNT": str(len(items)),
    }
    template = (SOURCE / "gallery.html").read_text(encoding="utf-8")
    if set(re.findall(r"%%([A-Z]+)%%", template)) != set(fields):
        raise ValueError("回放列表模板字段不一致")
    return re.sub(r"%%([A-Z]+)%%", lambda match: fields[match[1]], template)


def demo_files(gallery: str) -> dict[str, bytes]:
    experiment = bundled_page(ROOT / "reports")
    if not experiment or experiment.content.count(b"<body>") != 1:
        raise ValueError("请先生成并复核配套的可靠性实验页")
    paths = {
        "index.html": DOCS / "index.html",
        "lookup.html": DOCS / "lookup.html",
        "changes.html": DOCS / "changes.html",
        "forms.html": DOCS / "forms.html",
        "field.html": DOCS / "field.html",
        "grid.html": DOCS / "grid.html",
        "brief.html": DOCS / "brief.html",
        "targets.html": DOCS / "targets.html",
        "verification.html": DOCS / "verification.html",
        "examples/click-link.html": DOCS / "examples/click-link.html",
        "examples/confirm-v5.html": DOCS / "examples/confirm-v5.html",
        "examples/status-v5.html": DOCS / "examples/status-v5.html",
        "receipts.html": DOCS / "receipts.html",
        "summary.html": DOCS / "summary.html",
        "examples/coupon-v4.html": DOCS / "examples/coupon-v4.html",
        "examples/hover-v4.html": DOCS / "examples/hover-v4.html",
        "examples/interrupted-v4.html": DOCS / "examples/interrupted-v4.html",
        "examples/stop-v4.html": DOCS / "examples/stop-v4.html",
        "examples/subtotal-v4.html": DOCS / "examples/subtotal-v4.html",
        "report.html": DOCS / "report.html",
        "WebPilot.pdf": ROOT / "output/pdf/WebPilot.pdf",
        "demos/WebPilot.mp4": DEMOS / "WebPilot.mp4",
        "MiniWoB-LICENSE.txt": ROOT / "src/webpilot/web/static/previews/MiniWoB-LICENSE.txt",
    }
    notes = [
        "WebPilot · 多模态自主浏览器智能体",
        "",
        "请先解压整个文件夹，再用浏览器打开 index.html 观看 80 秒交互导览。",
        "按左右方向键切换片段。所有页面都能离线打开，无需安装 Python 或模型。",
        "点「新版实验」可试做表单变化判断、读表填表或同名站点问答。编号 01 至 10 为此前的实验。",
        "",
        "lookup.html　删掉一个筛选条件，对照模型抄错的行和程序的查表结果。可下载示例 CSV。",
        "changes.html　对比 16 种本地模拟表单变化下三版程序实际发送的操作和调用开销。",
        "forms.html　复查 MiniWoB++ 的读表填表任务，或在浏览器里自己试填。",
        "field.html　试着选一个时间，查看程序如何核对站名和末班车时间。",
        "grid.html　对照 12 张新表、24 个问题在两种起点下的模型作答记录，可选中另一行或展开原表。",
        "reliability.html　对照重复加购、预算、指令理解、动态入口、记忆、回答、输出格式和成本。",
        "本包仅含展示材料，逐次原始记录和复算脚本随源码提供。",
        "gallery.html　浏览所有完整任务回放，按图像输入、规则演练或重规划筛选。",
        "targets.html　在相同的网页上比较三种控件定位方式。",
        "examples/click-link.html　与只用 AX 的失败回放对照，查看自动模式如何选对链接。",
        "examples/confirm-v5.html　模拟操作员两次确认观星预约。第 5 步周六刚满员，第 7 步改约周日成功。",
        "examples/coupon-v4.html　第 6 步直接打开购物袋。在第 9 步的「上下文」中点击优惠码原文，回查第 2 步。",
        "examples/hover-v4.html　4 步查询同名书。先悬停展开，再点击查看馆藏。看第 1、2 步里编号 1 分别指向什么。",
        "examples/interrupted-v4.html　2 步回放。模拟加购时关闭服务，点“查看第 2 步加购记录”核对未收到回执的操作。",
        "examples/stop-v4.html　预算 318 元，最低有货价 319 元。模型先打开分类，程序在第 2 步核对页面并停止。",
        "examples/subtotal-v4.html　6 步核对背包小计，查看模型如何区分商品名称、单价和小计。",
        "verification.html　对照回答、页面回执与不同版本的核验结果。",
        "report.html　查看完整评测记录，按任务和种子比较用量、耗时和成功情况。",
        "receipts.html　对比 24 组模型实验，逐步查看哪些回执可由本机直接整理答案。",
        "summary.html　查看逐次确认任务的统计摘要，只有操作类别、结果和用量。",
        "examples/status-v5.html　只查订单状态，查看末步网页、答案和模型调用情况。",
        "brief.html　适合电脑与手机查看的一页简介。",
        "WebPilot.pdf　可打印的一页 A4 项目简介。",
        "demos/WebPilot.mp4　可在本地播放器中观看的无声导览视频。",
        "",
        "逐步回放",
        "",
    ]
    for ep in published():
        name = f"demos/{ep.key}.html"
        paths[name] = DEMOS / f"{ep.key}.html"
        notes.append(f"{name}　{ep.title}")
    notes.extend(
        [
            "",
            "画面来自真实 Chromium 运行记录。商城与图书馆均为本机模拟网站。",
            "BrowserGym 使用 MiniWoB++ 生成任务与奖励，许可和署名见 MiniWoB-LICENSE.txt。",
        ]
    )
    files = {
        "reliability.html": experiment.content.replace(b"<body>", b"<body data-demo>", 1),
        "gallery.html": gallery.encode(),
        "阅读说明.txt": ("\n".join(notes) + "\n").encode(),
    }
    for name, source in paths.items():
        if source.is_symlink() or not source.resolve().is_relative_to(ROOT):
            raise ValueError(f"不支持归档链接文件 {name}")
        files[name] = source.read_bytes()
    verify_showcase(files)
    verify_pdf(files["WebPilot.pdf"], files["brief.html"].decode())
    return files


def archive_bytes(files: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as bundle:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(f"WebPilot-Demo/{name}", (2026, 12, 30, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = (
                zipfile.ZIP_STORED if name.endswith(".mp4") else zipfile.ZIP_DEFLATED
            )
            bundle.writestr(info, data, compresslevel=7)
    return output.getvalue()


def package(gallery: str) -> bytes:
    return archive_bytes(demo_files(gallery))


def write_pages(directory: Path, gallery: str) -> None:
    """Publish only the same reviewed inputs as the portable demo, never the project root."""
    files = demo_files(gallery)
    # Keep the downloadable version self-contained and free of hosted-only links.
    files["WebPilot-demo.zip"] = archive_bytes(files)
    files["index.html"] = build_tour(hosted=True).encode()
    hosted_replays(files)
    files.update(hosted_report(files["reliability.html"]))
    files[".nojekyll"] = b""
    directory.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="回放列表 HTML，建议放到 docs 目录")
    parser.add_argument("--zip", type=Path, help="生成含全部配套回放和报告的演示包")
    parser.add_argument("--pages", type=Path, help="导出静态演示到新目录，无需启动服务")
    args = parser.parse_args()
    paths = [p for p in (args.out, args.zip, args.pages) if p]
    if not paths or len(set(paths)) != len(paths) or any(p.exists() for p in paths):
        parser.error("请指定不同的新文件路径")
    if args.pages and len(paths) > 1:
        parser.error("--pages 已包含回放列表和演示包，请单独使用")
    try:
        gallery = build()
        if args.pages:
            write_pages(args.pages, gallery)
            print("已导出静态演示", args.pages)
            return 0
        archive = package(gallery) if args.zip else None
        for target in paths:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(archive if target == args.zip and archive else gallery.encode())
            print(f"已写入 {len(published())} 个任务", target)
        return 0
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
