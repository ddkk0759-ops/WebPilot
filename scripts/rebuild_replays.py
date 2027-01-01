"""Check or refresh the renderer for public examples without changing their recordings."""

from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from hosted_replay import RECORD

from webpilot.web.replay import offline_html
from webpilot.web.trace import read_trace

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "docs" / "examples"
# Never pick up other recordings a user may have exported in this folder.
SOURCES = {
    name: EXAMPLES / f"{name}.zip"
    for name in (
        "click-link",
        "confirm-v5",
        "coupon-v4",
        "interrupted-v4",
        "status-v5",
        "stop-v4",
        "subtotal-v4",
    )
}
SOURCES["hover-v4"] = ROOT / "reports" / "reveal-v4-model" / "hover-3061-632.zip"


def record(page: bytes) -> bytes:
    if page.count(RECORD) != 1:
        raise ValueError("找不到唯一的回放数据")
    data, end, _ = page.split(RECORD, 1)[1].partition(b"</script>")
    if not end or not data:
        raise ValueError("回放数据不完整")
    return data


def pending() -> dict[Path, tuple[bytes, bytes]]:
    changes = {}
    for key, archive in SOURCES.items():
        path = EXAMPLES / f"{key}.html"
        if path.is_symlink() or archive.is_symlink():
            raise ValueError(f"{key} 不支持符号链接")
        original = path.read_bytes()
        rendered = offline_html(*read_trace(archive))
        if record(original) != record(rendered):
            raise ValueError(f"{key} 的任务、步骤或截图发生变化，请先核对原始轨迹")
        if original != rendered:
            changes[path] = (original, rendered)
    return changes


def refresh(changes: dict[Path, tuple[bytes, bytes]]) -> None:
    for path, (original, rendered) in changes.items():
        with TemporaryDirectory(dir=path.parent) as folder:
            temp = Path(folder) / path.name
            temp.write_bytes(rendered)
            if path.is_symlink() or path.read_bytes() != original:
                raise ValueError(f"检查期间 {path.name} 已变化，已停止更新")
            temp.chmod(path.stat().st_mode & 0o777)
            temp.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="仅同步记录完全一致的示例网页")
    args = parser.parse_args()
    try:
        changes = pending()
        if changes and not args.refresh:
            names = "、".join(p.name for p in changes)
            raise ValueError(
                f"{names} 需要更新。请执行 python scripts/rebuild_replays.py --refresh"
            )
        refresh(changes)
        print(f"已核对 {len(SOURCES)} 份回放，更新 {len(changes)} 份，任务记录和截图保持一致")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
