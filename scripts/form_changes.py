"""Record first-action effects on synthetic, local forms in an open-ended BrowserGym page."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

from webpilot.agent.forms import submission_issue
from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.gym_worker import Episode, read_dom
from webpilot.models import Action, Mode, Tool

PAGE = Path(__file__).with_suffix(".html")
TABLE = "Enter the value that corresponds with each label into the form and submit when done."
GOALS = {
    TABLE: ("fill", "click", "enter", "spacebar"),
    "Select Express and click Submit.": ("check",),
    "Select Express from the list and click Submit.": ("select",),
}
PROPOSALS = {
    "fill": Action(tool=Tool.FILL, target=2, value="P8"),
    "click": Action(tool=Tool.CLICK, target=3),
    "enter": Action(tool=Tool.PRESS, target=2, value="Enter"),
    "spacebar": Action(tool=Tool.PRESS, target=3, value="Space"),
    "check": Action(tool=Tool.CHECK, target=1, value="true"),
    "select": Action(tool=Tool.SELECT, target=1, value="Express"),
}


@dataclass(frozen=True)
class Example:
    route: str
    change: str
    stale: bool


def examples(goal: str) -> Iterator[Example]:
    steady = ["stable", "clock", "position"]
    changed = ["autofill", "label", "extra"]
    if goal == TABLE:
        steady += ["order", "redraw", "unrelated"]
        changed += ["source", "clear", "space", "duplicate", "hidden", "loading", "renamed"]
    for route in GOALS[goal]:
        for change in steady + changed:
            yield Example(route, change, change in changed)


@contextmanager
def environment(goal: str) -> Iterator[Any]:
    from browsergym.core.action.highlevel import HighLevelActionSet
    from browsergym.core.env import BrowserEnv
    from browsergym.core.task import OpenEndedTask

    actions = HighLevelActionSet(subsets=["bid"], multiaction=False, strict=True)
    env = BrowserEnv(
        OpenEndedTask,
        {"start_url": "about:blank", "goal": goal},
        tags_to_mark="all",
        headless=True,
        slow_mo=0,
        timeout=2500,
        action_mapping=actions.to_python_code,
    )
    try:
        env.reset(seed=42)
        yield env
    finally:
        env.close()


def prepare(env: Any, route: str) -> Episode:
    page = env.page
    page.set_content(PAGE.read_text("utf-8"))
    page.evaluate("route => window.prepare(route)", route)
    return Episode(env, "local-form", Mode.AUTO, env._get_obs())


def record(env: Any, case: Example) -> dict[str, Any]:
    worker = prepare(env, case.route)
    page = worker.page
    obs, _ = worker.observe()
    action = PROPOSALS[case.route]
    if issue := submission_issue(worker.goal, obs, action):
        raise ValueError(f"动作在变化前已经无效 {case} {issue}")
    original = page.evaluate("window.snapshot()")
    page.evaluate("name => window.change(name)", case.change)
    current = page.evaluate("window.snapshot()")
    if page.evaluate("window.events.length"):
        raise ValueError(f"变化脚本不应产生表单事件 {case}")
    reply = worker.act(action.model_dump(mode="json"))
    events = page.evaluate("window.events")
    fresh = worker.dom == read_dom(page)
    return {
        "route": case.route,
        "change": case.change,
        "reobserve": case.stale,
        "action": action.model_dump(mode="json"),
        "channels": obs.channels,
        "before": original,
        "current": current,
        "events": events,
        "worker": "ok" if reply["ok"] else reply.get("code", "error"),
        "fresh": fresh,
    }


def sources() -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in [Path(__file__), PAGE]}


def run(path: Path) -> None:
    import browsergym.core

    header = {
        "experiment": "local-form-changes",
        "engine": version("browsergym-core"),
        "playwright": version("playwright"),
        "code": fingerprint_code(),
        "sources": sources(),
    }
    try:
        with path.open("x", encoding="utf-8") as output:
            output.write(json.dumps(header) + "\n")
            for goal in GOALS:
                with environment(goal) as env:
                    for case in examples(goal):
                        row = record(env, case)
                        output.write(
                            json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                        )
                        output.flush()
                        print(
                            case.route,
                            case.change,
                            row["events"],
                            row["worker"],
                            row["fresh"],
                            flush=True,
                        )
    finally:
        browsergym.core._get_global_playwright().stop()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", required=True, type=Path, help="新 JSONL，拒绝覆盖")
    args = cli.parse_args()
    try:
        run(args.out)
    except (OSError, ValueError) as error:
        cli.error(str(error))
