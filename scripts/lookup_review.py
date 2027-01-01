"""Cross-check fresh starts and injected format errors separately on identical pages."""

from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path

import reproduce
from directory_study import digest
from lookup_site import DETAIL, schedule
from lookup_study import Score, read

from webpilot.browser.perception import fingerprint
from webpilot.web.trace import read_trace

VERSIONS = {
    "original": reproduce.V5_PRE_RETRY,
    "revised": reproduce.V5_FIELD_RETRY,
    "evidence": reproduce.V5_FIELD_EVIDENCE,
    "position": reproduce.V5_ROW_POSITION,
}
COLUMNS = ("passed", "direct", "invalid", "retries", "images", "calls", "tokens", "hinted")


def compare(root: Path) -> dict[str, list[Score]]:
    groups = {}
    ids: set[str] = set()
    frames: dict[int, tuple[str, str]] = {}
    browser = ""
    for prefix in ("live-", ""):
        for version, source in VERSIONS.items():
            name = prefix + version
            folder = root / name
            actual = json.loads((folder / "protocol.json").read_bytes())["browser"]
            if browser and browser != actual:
                raise ValueError("浏览器版本不同")
            browser = actual
            rows = read(folder, source, not prefix)
            for q, row in zip(schedule(), rows, strict=True):
                if row.uid in ids:
                    raise ValueError("不能跨版本复用运行")
                ids.add(row.uid)
                _, steps = read_trace(folder / (q.key + ".zip"))
                first = steps[0].observation
                # Position-aware fingerprints also bind the count of physical
                # rows. Compare all other observations and pixels unchanged.
                if first.aligned_fields != (len(q.card.items) if version == "position" else 0):
                    raise ValueError("首屏与行位置检查记录不一致")
                if row.page != fingerprint(first):
                    raise ValueError("首屏指纹与文字或布局不一致")
                content = first.model_dump_json(exclude={"aligned_fields", "fingerprint"})
                identity = (row.screen, digest(content.encode()))
                if frames.setdefault(q.index, identity) != identity:
                    raise ValueError("同卡片的首屏或文字不一致")
                if any(s.usage.calls != 1 for s in steps[int(not prefix) :]):
                    raise ValueError("每个真实模型步骤应对应一次调用")
                for i, step in enumerate(steps):
                    text = step.context.text if step.context else ""
                    if '"value":"原文"' in text and (
                        version == "original"
                        or not i
                        or steps[i - 1].outcome.code != "invalid_decision"
                        or steps[i - 1].observation.fingerprint != step.observation.fingerprint
                    ):
                        raise ValueError("回答示例与错误或页面不对应")
                    pair = json.dumps({"字段名": q.label, "字段值": q.expected}, ensure_ascii=False)
                    grounded = "按标题和字段核对到页面数据" in text
                    eligible = version in {"evidence", "position"}
                    if (i == 0 and grounded != eligible) or (
                        grounded
                        and (
                            not eligible
                            or (
                                version == "position"
                                and step.observation.aligned_fields != len(q.card.items)
                            )
                            or pair not in text
                            or step.observation.url != DETAIL
                            or any(
                                word not in step.observation.text or word not in step.observation.ax
                                for word in (q.card.name, q.label, q.expected)
                            )
                        )
                    ):
                        raise ValueError("给出的字段提示缺乏对应页面证据")
            groups[name] = rows
    return groups


def summary(groups: dict[str, list[Score]]) -> dict[str, dict[str, int]]:
    return {
        name: {column: sum(getattr(r, column) for r in cohort) for column in COLUMNS}
        for name, cohort in groups.items()
    }


def export(groups: dict[str, list[Score]]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(
        (
            "启动条件",
            "版本",
            "样本",
            "页面",
            "字段",
            "参考值",
            "指令",
            "通过",
            "首次通过",
            "额外格式错误",
            "额外重规划",
            "图片",
            "模型调用",
            "Token",
            "示例次数",
            "轨迹",
        )
    )
    for name, rows in groups.items():
        live = name.startswith("live-")
        for q, row in zip(schedule(), rows, strict=True):
            writer.writerow(
                (
                    "模型起步" if live else "注入一次无效动作",
                    name.removeprefix("live-"),
                    q.key,
                    q.card.name,
                    q.label,
                    q.expected,
                    q.request().goal,
                    *(int(getattr(row, k)) for k in COLUMNS),
                    f"{name}/{q.key}.zip",
                )
            )
    return stream.getvalue().encode("utf-8-sig")


def files(groups: dict[str, list[Score]]) -> dict[str, bytes]:
    return {
        "runs.csv": export(groups),
        "summary.json": (json.dumps(summary(groups), ensure_ascii=False, indent=2) + "\n").encode(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--write", type=Path)
    args = parser.parse_args()
    root = args.check or args.write
    for source in VERSIONS.values():
        with reproduce.prepared_source(source) as src:
            reproduce.verify_source(source, src)
    groups = compare(root)
    for name, content in files(groups).items():
        path = root / name
        if args.write and not path.exists():
            with path.open("xb") as stream:
                stream.write(content)
        if path.read_bytes() != content:
            raise ValueError(f"逐次记录或汇总不一致 {path.name}")
    print("版本 通过 首次通过 额外无效决策 额外重规划 图片 调用 Token 格式示例")
    for name, counts in summary(groups).items():
        print(name, *counts.values())


if __name__ == "__main__":
    main()
