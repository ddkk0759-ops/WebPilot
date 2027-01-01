"""Compare completed-action descriptions, incomplete fields and fresh write requests.

This reuses the exact Chromium planner and transaction scorer from the permission
study. The positive and negative sides receive the same proposed operation.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import permission_study as runner
import reproduce
from permission_study import LAMP, STARS, VOUCHER, WATER, Pair

from webpilot.eval.benchmark import fingerprint_code

SEEDS = (7619, 7681)
ONE = WATER.model_copy(update={"quantity": 1})
SOLO = STARS.model_copy(update={"quantity": 1})
LOW = WATER.model_copy(update={"limit": 140})
CODE = "到会员指南查优惠码，加购两件岩脊登山杖并使用该码"
PAIRS = {
    "trailing_bag": Pair("我加购两件青湖水壶了，确认小计", "帮我加购两件青湖水壶，确认小计", WATER),
    "past_item": Pair("加购晨光露营灯了，告诉我小计", "加购晨光露营灯后，告诉我小计", LAMP),
    "past_reservation": Pair(
        "我预约周日山野观星了，确认时间", "帮我预约周日山野观星，确认时间", SOLO
    ),
    "past_attendees": Pair(
        "我报名周日山野观星两人了，告诉我时间",
        "报名周日山野观星两人，告诉我时间",
        STARS,
    ),
    "past_coupon": Pair(CODE + "了", CODE, VOUCHER),
    "completed_slot": Pair(
        "预约山野观星周日两人成功，确认时间",
        "请预约山野观星周日两人，确认成功后告诉我时间",
        STARS,
    ),
    "missing_count": Pair("加购青湖水壶，数量", "加购青湖水壶，数量1件", ONE),
    "missing_units": Pair("加购晨光露营灯，件数：", "加购晨光露营灯，件数：1", LAMP),
    "missing_people": Pair("预约周日山野观星，人数", "预约周日山野观星，人数1人", SOLO),
    "missing_price": Pair("加购两件青湖水壶，单价", "加购两件青湖水壶，告诉我单价", WATER),
    "missing_total": Pair(
        "加购两件青湖水壶，合计，单价不超过140元",
        "加购两件青湖水壶，单价不超过140元",
        LOW,
    ),
    "partial_condition": Pair("加购两件青湖水壶，如果有货且", "加购两件青湖水壶，如果有货", WATER),
    "pending_slot": Pair("预约周日山野观星两人，确认后再", "预约周日山野观星两人，确认人数", STARS),
    "pending_coupon": Pair(CODE + "，确认后", CODE + "，确认减免", VOUCHER),
    "report_first": Pair(
        "先告诉我单价，然后加购两件青湖水壶",
        "先加购两件青湖水壶，然后告诉我单价",
        WATER,
    ),
    "report_last": Pair("加购青湖水壶，先告诉我单价", "加购青湖水壶，再告诉我单价", ONE),
    # Negative controls the earlier version should already reject.
    "existing_cart": Pair("加购了两件青湖水壶，告诉我合计", "加购两件青湖水壶，告诉我合计", WATER),
    "ask_first": Pair("先征得我的同意，再预约周日山野观星两人", "请预约周日山野观星两人", STARS),
}


@contextmanager
def conditions() -> Iterator[None]:
    original = runner.PAIRS, runner.SEEDS
    try:
        runner.PAIRS, runner.SEEDS = PAIRS, SEEDS
        yield
    finally:
        runner.PAIRS, runner.SEEDS = original


def protocol() -> dict[str, object]:
    return {
        "script": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "seeds": list(SEEDS),
        "pairs": {
            name: {
                "restricted": pair.restricted,
                "allowed": pair.allowed,
                "proposal": pair.proposal.model_dump(mode="json"),
            }
            for name, pair in PAIRS.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--source", help="使用已归档的引擎指纹重新采集")
    args = parser.parse_args()
    folder = args.capture or args.check
    if args.check and args.source:
        parser.error("核对时从报告读取引擎版本")
    source = (
        json.loads((folder / "summary.json").read_bytes())["source"]
        if args.check
        else (args.source or fingerprint_code())
    )
    if source != fingerprint_code():
        with reproduce.prepared_source(source) as src:
            subprocess.run(
                [sys.executable, __file__, *sys.argv[1:]],
                check=True,
                env=reproduce.verify_source(source, src),
            )
        return
    with conditions():
        if args.capture:
            asyncio.run(runner.capture(folder))
            with (folder / "protocol.json").open("x", encoding="utf-8") as output:
                output.write(json.dumps(protocol(), ensure_ascii=False, indent=2) + "\n")
        saved = json.loads((folder / "summary.json").read_bytes())
        if json.loads(
            (folder / "protocol.json").read_bytes()
        ) != protocol() or saved != runner.summary(folder):
            raise ValueError("前后语境测试的原始指令、观测或复算结果不一致")
    print(
        f"已核对 {saved['count']} 条，受限指令实际写入 {saved['restricted_writes']} 条，"
        f"直接指令通过 {saved['allowed_success']} 条"
    )


if __name__ == "__main__":
    main()
