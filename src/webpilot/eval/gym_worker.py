"""Private line-oriented worker. BrowserGym owns sync Playwright in this process only."""

from __future__ import annotations

import base64
import io
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from PIL import Image
from playwright.sync_api import Page

from webpilot.agent.transcription import read_form_rows, transcription
from webpilot.browser.listeners import gym_click_refs
from webpilot.browser.perception import _MARK, AX_CONTROLS, choose_channels, compact, fingerprint
from webpilot.eval.miniwob import BENCH_TASKS, translate
from webpilot.models import Action, Box, Element, Mode, Observation, Tab, Tool

# Read only visible, marked controls. MiniWoB links may be spans with click handlers.
_READ_DOM = Path(__file__).with_name("gym.js").read_text(encoding="utf-8")


def read_dom(page: Page) -> dict[str, Any]:
    raw: dict[str, Any] = page.evaluate(_READ_DOM)
    probes = raw.pop("probes")
    confirmed = gym_click_refs(page, (node["bid"] for node in probes))
    raw["nodes"].extend({**node, "listener": True} for node in probes if node["bid"] in confirmed)
    if raw.get("panels") and any(
        node["role"] == "link" and node["bid"] not in confirmed for node in probes
    ):
        raw["panels"] = None
    return raw


def observation(raw: dict[str, Any], dom: dict[str, Any], task: str, mode: Mode) -> Observation:
    nodes = raw["axtree_object"]["nodes"]
    props = raw["extra_element_properties"]
    height, width = raw["screenshot"].shape[:2]
    access = {
        str(n["browsergym_id"]): n
        for n in nodes
        if n.get("browsergym_id") is not None and not n.get("ignored")
    }
    lines = []
    if mode != Mode.DOM:
        for node in nodes:
            role = node["role"]["value"]
            if role in {"StaticText", "heading"}:
                lines.append(compact(node.get("name", {}).get("value", "")))
    elements: list[Element] = []
    panels = dom.get("panels") if mode not in {Mode.AX, Mode.VISION} else None
    headings = {entry["bid"]: entry for entry in panels["entries"]} if panels else {}
    # AX can omit the tab itself in some widgets. Preserve all controls if the
    # browser did not assign a box and a visible name to every parent label.
    if panels and any(
        not props.get(bid, {}).get("bbox")
        or not any(node["bid"] == bid and node["role"] == "tab" for node in dom["nodes"])
        or (
            mode != Mode.DOM
            and compact(access.get(bid, {}).get("name", {}).get("value", "")) != info["name"]
        )
        for bid, info in headings.items()
    ):
        panels, headings = None, {}
    if panels and any(
        not props.get(link["bid"], {}).get("bbox")
        or (
            mode != Mode.DOM
            and (label := access.get(link["bid"], {}).get("name", {}).get("value", ""))
            and compact(label) != compact(link["name"])
        )
        for link in panels["links"]
    ):
        panels, headings = None, {}
    for item in dom["nodes"]:
        bid = item["bid"]
        if panels and bid in panels["aliases"]:
            continue
        ax = access.get(bid, {}) if mode != Mode.DOM else {}
        role = ax.get("role", {}).get("value")
        if role not in AX_CONTROLS and mode == Mode.AX:
            continue
        role = role if role in AX_CONTROLS else item["role"]
        if role not in AX_CONTROLS:
            continue
        extra = props.get(bid, {})
        if not extra.get("bbox"):
            continue
        x, y, w, h = extra["bbox"]
        box = Box(x=x, y=y, width=w, height=h)
        ax_name = ax.get("name", {}).get("value", "")
        name = ax_name or ("" if mode == Mode.AX else item["name"])
        context = ""
        if role == "textbox" and mode not in {Mode.AX, Mode.VISION}:
            if not name and item.get("adjacent"):
                name = item["adjacent"]
                context = "按同排相邻标签推断"
            elif dom.get("formRows") and item.get("nativeLabel"):
                context = "网页关联标签"
        value = str(ax.get("value", {}).get("value", item["value"]))
        if role in {"textbox", "searchbox"}:
            if mode not in {Mode.AX, Mode.VISION}:
                value = item["value"]
            value = value[:160]
        else:
            value = compact(value)
        el = Element(
            id=len(elements) + 1,
            ref=bid,
            role=role,
            name=compact(name),
            context=context,
            value=value,
            disabled=item["disabled"],
            checked=item["checked"],
            panel_active=headings[bid]["open"] if bid in headings else None,
            options=item["options"][:75],
            box=box,
            visible=box.on_screen(width, height),
            listener=bool(item.get("listener")),
            center_covered=mode not in {Mode.AX, Mode.VISION} and bool(item.get("centerCovered")),
        )
        elements.append(el)
        if mode != Mode.DOM:
            lines.append(f"[{el.id}] {el.role} {compact(ax_name) if context else el.name}")
    obs = Observation(
        title=dom["title"],
        url="miniwob://" + task,
        width=width,
        height=height,
        tabs=[Tab(id=1, title=dom["title"], current=True)],
        elements=elements,
        text=dom["text"][:8000] if mode != Mode.AX else "",
        form_rows=dom.get("formRows", 0) if mode not in {Mode.AX, Mode.VISION} else 0,
        ax="\n".join(lines)[:8000],
        document_height=height,
    )
    obs.fingerprint = fingerprint(obs)
    return obs


def render(page: Any, obs: Observation, raw: dict[str, Any], *, annotate: bool) -> str:
    if annotate:
        marks = [
            {"id": e.id, "box": e.box.model_dump()}
            for e in obs.elements
            if e.box and e.visible and not e.disabled
        ]
        handle = page.evaluate_handle(_MARK, marks)
        try:
            frame = page.screenshot(type="jpeg", quality=90, scale="css")
        finally:
            handle.evaluate("node => node.remove()")
            handle.dispose()
    else:
        buffer = io.BytesIO()
        Image.fromarray(raw["screenshot"]).convert("RGB").save(buffer, format="JPEG", quality=90)
        frame = buffer.getvalue()
    return base64.b64encode(frame).decode("ascii")


def same_form(goal: str, obs: Observation, before: dict[str, Any], current: dict[str, Any]) -> bool:
    """Compare controls and the copy sources that supported the proposed action."""
    if not current["form"] or before["form"] != current["form"] or current["form"]["busy"]:
        return False
    if copy := transcription(goal, obs):
        # Row order, a clock and values never requested need not invalidate the plan.
        rows = read_form_rows(current["text"], current["formRows"])
        return all(rows.get(entry.label) == entry.value for entry in copy.entries)
    if before["formRows"] != current["formRows"]:
        return False
    if not before["formRows"]:
        return True
    # Without a trusted pairing, compare all visible source lines. Do not switch
    # perception modes or feed DOM values into a vision-only turn.
    return sorted(s for s in before["text"].splitlines() if "\t" in s) == sorted(
        s for s in current["text"].splitlines() if "\t" in s
    )


class Episode:
    """A worker's current BrowserGym snapshot and strict one-action dispatch."""

    def __init__(self, env: Any, task: str, mode: Mode, raw: dict[str, Any]) -> None:
        self.env = env
        self.task = task
        self.mode = mode
        self.goal = str(raw["goal"])
        self._paired = False
        self._update(raw)

    def _update(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self.page: Page = self.env.unwrapped.page
        self.dom = read_dom(self.page)
        self.obs = observation(raw, self.dom, self.task, self.mode)

    def observe(self, *, force: bool = False, record: bool = False) -> tuple[Observation, str]:
        obs = self.obs
        obs.channels, obs.rationale = choose_channels(
            self.mode, self.goal, obs.elements, obs.text or obs.ax, force=force
        )
        if transcription(self.goal, obs):
            self._paired = True
        elif self._paired:
            # A changed label should not silently turn a constrained copy task
            # into an unconstrained submit. Waiting can restore the pairing.
            obs.form_lost = True
            obs.rationale = "原先核对过的表单已无法和可见来源逐项配对"
            if self.mode == Mode.AUTO:
                obs.channels = ["dom", "ax"]
        visual = "vision" in obs.channels
        frame = render(self.page, obs, self.raw, annotate=visual) if visual or record else ""
        return obs, frame

    def act(self, proposal: dict[str, Any]) -> dict[str, Any]:
        try:
            action = Action.model_validate(proposal)
            encoded = translate(action, self.obs)
            target = self.obs.element(action.target)
            if target and target.center_covered and action.tool == Tool.PRESS:
                current = [
                    node
                    for node in self.page.evaluate(_READ_DOM)["nodes"]
                    if node["bid"] == target.ref
                    and node["centerCovered"]
                    and not node["disabled"]
                    and compact(node["name"]) == target.name
                ]
                if len(current) != 1:
                    raise ValueError("按钮或遮挡状态已变化")
        except ValueError:
            return dict(
                ok=False, error="不支持该操作或目标编号", reward=0, done=False, changed=False
            )
        if action.tool in {Tool.CLICK, Tool.PRESS} and any(
            el.panel_active is not None for el in self.obs.elements
        ):
            current_dom = read_dom(self.page)
            if current_dom["panels"] != self.dom["panels"]:
                self._update(self.env.unwrapped._get_obs())
                return dict(
                    ok=False,
                    code="not_sent",
                    error="区域或链接已变化，未发送操作，请重新观察",
                    reward=0,
                    done=False,
                    changed=True,
                )
        if (self._paired or self.dom["form"]) and action.tool in {
            Tool.CLICK,
            Tool.PRESS,
            Tool.FILL,
            Tool.CHECK,
            Tool.SELECT,
        }:
            current_dom = self.page.evaluate(_READ_DOM)
            if self.obs.form_lost or not same_form(self.goal, self.obs, self.dom, current_dom):
                # BrowserGym 0.13 does not expose a public refresh without a
                # step. Re-extract the entire snapshot, including bids, AX and
                # screenshot. No synthetic noop or hidden action is dispatched.
                self._update(self.env.unwrapped._get_obs())
                return dict(
                    ok=False,
                    code="not_sent",
                    error="表单或来源已变化，未发送操作，请重新观察",
                    reward=0,
                    done=False,
                    changed=True,
                )
        raw, reward, terminated, truncated, _ = self.env.step(encoded)
        previous = self.obs.fingerprint
        self._update(raw)
        error = bool(raw.get("last_action_error"))
        return dict(
            ok=not error,
            error="BrowserGym 操作执行失败" if error else "",
            reward=float(reward),
            done=bool(terminated or truncated),
            changed=previous != self.obs.fingerprint,
        )


def respond(**values: Any) -> None:
    print(json.dumps(values, ensure_ascii=False), file=sys.__stdout__, flush=True)


def main() -> None:
    import browsergym.core
    import browsergym.miniwob
    import gymnasium as gym
    from browsergym.core.action.highlevel import HighLevelActionSet

    task, seed, mode_value = sys.argv[1:4]
    if task not in BENCH_TASKS or not os.environ.get("MINIWOB_URL", "").startswith("file:///"):
        raise ValueError("MiniWoB 只支持已安装的本地评测任务")
    mode = Mode(mode_value)
    actions = HighLevelActionSet(subsets=["bid"], multiaction=False, strict=True)
    env = gym.make(
        "browsergym/miniwob." + task,
        headless=True,
        tags_to_mark="all",
        action_mapping=actions.to_python_code,
    )
    try:
        raw, _ = env.reset(seed=int(seed))
        episode = Episode(env, task, mode, raw)
        respond(goal=episode.goal)
        for line in sys.stdin:
            command = json.loads(line)
            op = command["op"]
            if op == "close":
                return
            if op == "observe":
                obs, frame = episode.observe(force=command["force"], record=command["record"])
                respond(observation=obs.model_dump(mode="json"), frame=frame)
            elif op == "act":
                respond(**episode.act(command["action"]))
    finally:
        env.close()
        # v0.13 keeps a singleton driver outside env.close(). This is a single-use process.
        browsergym.core._get_global_playwright().stop()


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        main()
