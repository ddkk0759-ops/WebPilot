"""Produce an 80-second silent MP4 of selected real steps, using Playwright and FFmpeg.

Requires an ffmpeg with libx264. The web app, demos and normal tests don't require ffmpeg.
Only local, verified recordings are read. No agent run or network access is involved.
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from build_tour import assemble, build
from playwright.async_api import Error, async_playwright

WIDTH, HEIGHT, FPS = 1600, 900, 24


async def capture(source: str, frames: list[Path]) -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--disable-gpu"])
        try:
            page = await browser.new_page(
                viewport={"width": WIDTH, "height": HEIGHT},
                locale="zh-CN",
                offline=True,
                device_scale_factor=1,
            )
            page.set_default_timeout(45_000)
            await page.goto(f"{source}?view=recording")
            await page.locator(".recording .stage").wait_for()
            # A continuous time indicator is encoded separately at the final frame rate.
            await page.locator(".record-bar").evaluate("bar => bar.hidden = true")
            for index, target in enumerate(frames):
                await page.evaluate("(n) => location.hash = 'scene-' + n", index + 1)
                await page.locator(f'.stage[data-scene="{index}"]').wait_for()
                fits = await page.evaluate("""async () => {
                    await document.fonts.ready;
                    await Promise.all([...document.images].map(img => img.decode()));
                    return document.documentElement.scrollWidth <= innerWidth &&
                      document.documentElement.scrollHeight <= innerHeight &&
                      document.querySelector('.stage').getBoundingClientRect().bottom < innerHeight-40;
                }""")
                if not fits:
                    raise ValueError(f"第 {index + 1} 幕超出录制区域，请检查中文字体")
                await page.screenshot(path=target, animations="disabled")
        finally:
            await browser.close()


def timeline(folder: Path, story: dict[str, Any]) -> tuple[list[Path], int]:
    """Chapter marks and keyframes share the duration of the interactive tour."""
    chapters = {item["start"]: item["title"] for item in story["chapters"]}
    scenes = story["scenes"]
    images = []
    clock = 0
    playlist = ["ffconcat version 1.0"]
    metadata = [";FFMETADATA1", "title=WebPilot · 多模态自主浏览器智能体"]
    for i, scene in enumerate(scenes):
        name = f"frame-{i:02d}.png"
        images.append(folder / name)
        playlist.extend((f"file '{name}'", f"duration {scene['duration']}"))
        if i in chapters:
            end = min((j for j in chapters if j > i), default=len(scenes))
            seconds = sum(row["duration"] for row in scenes[i:end])
            metadata.extend(
                [
                    "[CHAPTER]",
                    "TIMEBASE=1/1000",
                    f"START={clock * 1000}",
                    f"END={(clock + seconds) * 1000}",
                    "title=" + chapters[i],
                ]
            )
        clock += scene["duration"]
    playlist.append(f"file '{images[-1].name}'")
    (folder / "frames.txt").write_text("\n".join(playlist) + "\n", encoding="utf-8")
    (folder / "chapters.txt").write_text("\n".join(metadata) + "\n", encoding="utf-8")
    return images, clock


def encode(binary: str, folder: Path, seconds: int, target: Path) -> None:
    graph = (
        f"[0:v]fps={FPS},format=yuv420p[base];"
        f"color=c=0xdbe2ee:s=1472x6:r={FPS}:d={seconds}[track];"
        f"color=c=0x244fdf:s=1472x6:r={FPS}:d={seconds}[progress];"
        f"[track][progress]overlay=x='-w+w*t/{seconds}':y=0:shortest=1[bar];"
        "[base][bar]overlay=x=64:y=866:shortest=1,format=yuv420p[complete]"
    )
    working = folder / "tour.mp4"
    args = [
        binary,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-filter_complex_threads",
        "1",
        "-threads",
        "1",
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        "frames.txt",
        "-f",
        "ffmetadata",
        "-i",
        "chapters.txt",
        "-filter_complex",
        graph,
        "-map",
        "[complete]",
        "-map_metadata",
        "1",
        "-map_chapters",
        "1",
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "1",
        "-preset",
        "veryfast",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-t",
        str(seconds),
        str(working),
    ]
    subprocess.run(args, cwd=folder, check=True)
    subprocess.run(
        [
            binary,
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-threads",
            "1",
            "-i",
            str(working),
            "-map",
            "0:v:0",
            "-f",
            "null",
            "-",
        ],
        check=True,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    with working.open("rb") as source, target.open("xb") as dest:
        shutil.copyfileobj(source, dest)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", default="ffmpeg", help="带 libx264 的 ffmpeg 文件路径")
    parser.add_argument("--out", type=Path, required=True, help="新的 MP4 输出路径")
    args = parser.parse_args()
    executable = shutil.which(args.ffmpeg)
    if not executable:
        parser.error("缺少可执行的 ffmpeg，请使用 --ffmpeg 指定路径")
    if args.out.exists() or args.out.suffix.lower() != ".mp4":
        parser.error("请指定新的 .mp4 文件路径")
    try:
        with tempfile.TemporaryDirectory(prefix="webpilot-tour-") as name:
            folder = Path(name)
            html = folder / "index.html"
            story = assemble()
            html.write_text(build(story), encoding="utf-8")
            frames, seconds = timeline(folder, story)
            print(f"开始读取 {len(frames)} 个回放片段，共 {seconds} 秒", flush=True)
            asyncio.run(capture(html.as_uri(), frames))
            print("片段已检查，开始编码", flush=True)
            encode(str(Path(executable).resolve()), folder, seconds, args.out)
            print("已完成解码检查", args.out.resolve())
    except (Error, subprocess.CalledProcessError, OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
