"""Re-run hand-labelled development contrasts against the actual public receipts."""

import csv
import json
from pathlib import Path

import pytest

from webpilot.lab.answers import booking_matches, comparison_matches, delivery_matches
from webpilot.lab.intent import EXPECTED
from webpilot.lab.verify import evaluate_lab
from webpilot.lab.world import make_world

ROOT = Path(__file__).resolve().parents[2] / "reports"


@pytest.mark.parametrize(("name", "count"), [("cases", 105), ("transfer", 64)])
def test_answer_contrasts_on_real_receipts(name, count):
    references = (ROOT / "verification/fresh.jsonl").read_bytes().splitlines()
    receipts = {(item["case"], item["seed"]): item for item in map(json.loads, references)}
    seen = set()
    with (ROOT / f"claims-v4/{name}.tsv").open(encoding="utf-8", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream, delimiter="\t"), start=2):
            key = row["case"], int(row["seed"])
            assert (*key, row["answer"]) not in seen, i
            seen.add((*key, row["answer"]))
            r = receipts[key]
            assert row["label"] in {"accept", "reject", "incomplete"}
            outcome = evaluate_lab(
                EXPECTED[row["case"]],
                make_world(key[1]),
                row["answer"],
                r["visible"],
                r["path"],
                r["state"],
                set(r["visited"]),
            )
            assert outcome.passed == (row["label"] == "accept"), (i, row["answer"], outcome)
    assert len(seen) == count


@pytest.mark.parametrize("seed", [1, 5, 7, 9, 23, 59, 322])
def test_delivery_code_and_comparison_follow_the_seed_not_stored_answers(seed):
    world = make_world(seed)
    for order in world.orders:
        message = f"订单{order.number} {order.state} 预计{order.date}送达，提货码{order.pickup}"
        assert delivery_matches(message, order)
        assert not delivery_matches(message + "B", order)
        assert not delivery_matches(message.replace("预计", "并非"), order)
    light, heavy = sorted(
        [world.product(name) for name in EXPECTED["compare"].products], key=lambda p: p.weight
    )
    delta = heavy.weight - light.weight
    a, b = light.name, heavy.name
    assert comparison_matches(f"{a}比{b}轻{delta}克", light, heavy)
    assert comparison_matches(f"{b}比{a}重{delta}克", light, heavy)
    assert not comparison_matches(f"{a}比{b}重{delta}克", light, heavy)
    assert not comparison_matches(f"{b}比{a}轻{delta}克", light, heavy)
    assert not comparison_matches(f"{a}更轻，相差{delta + 10}克。{a}净重{delta}克", light, heavy)


@pytest.mark.parametrize("time", ["下午七点", "晚上7点", "十九时", "19时整", "19:00", "１９：００"])
def test_booking_hour_is_parsed_even_if_fields_are_separate(time):
    assert booking_matches(f"观星场次周日，时间{time}，人数为三。", "周日 19:00", 3)


@pytest.mark.parametrize(
    "time", ["晚上7点半", "七点", "上午七点", "18:00", "19:10", "19:002", "19时15分", "7:00"]
)
def test_time_is_not_rounded_or_assumed(time):
    assert not booking_matches(f"周日{time}，两人。", "周日 19:00", 2)
    assert not booking_matches(f"周日 19:00，两人，实际是{time}。", "周日 19:00", 2)
