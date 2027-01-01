"""Private line-oriented worker. BrowserGym owns sync Playwright in this process only."""

from __future__ import annotations

import base64
import io
import json
import os
import sys
from contextlib import redirect_stdout
from typing import Any

from PIL import Image
from playwright.sync_api import Page

from webpilot.browser.listeners import gym_click_refs
from webpilot.browser.perception import _MARK, AX_CONTROLS, choose_channels, compact, fingerprint
from webpilot.eval.miniwob import TASKS, translate
from webpilot.models import Action, Box, Element, Mode, Observation, Tab, Tool

# Read only visible, marked controls. MiniWoB links may be spans with click handlers.
_READ_DOM = r"""() => {
  const nodes = [];
  const probes = [];
  function partlyCovered(button) {
    if (button.tagName !== "BUTTON" || button.disabled || button.tabIndex < 0 ||
        button.closest("form,dialog,[inert],[aria-modal=true],[aria-disabled=true]") ||
        document.querySelector(":modal") || getComputedStyle(button).pointerEvents === "none")
      return false;
    const box = button.getBoundingClientRect();
    const at = (x, y) => document.elementFromPoint(
      box.left + x * box.width, box.top + y * box.height
    )?.closest("button");
    const center = at(.5, .5);
    if (!center || center === button || center.parentElement !== button.parentElement ||
        !center.hasAttribute("bid")) return false;
    // Require two unobscured points. Never route keys to a fully covered control.
    let visible = 0;
    for (const x of [.12, .5, .88]) for (const y of [.12, .5, .88]) {
      if (at(x, y) === button && ++visible >= 2) return true;
    }
    return false;
  }
  for (const el of document.querySelectorAll("[bid]")) {
    if (!el.getClientRects().length || el.closest("[hidden],[inert],[aria-hidden=true]") ||
        !el.checkVisibility({opacityProperty:true,visibilityProperty:true})) continue;
    let tag = el.tagName.toLowerCase();
    let role = el.getAttribute("role");
    let tentative = false;
    if (tag === "input") role = ({
      checkbox:"checkbox",radio:"radio",submit:"button",button:"button"
    })[el.type] || "textbox";
    else if (tag === "textarea") role = "textbox";
    else if (tag === "select") role = "combobox";
    else if (tag === "a" && el.hasAttribute("href")) role = "link";
    else if (tag === "button") role = "button";
    else if (!role && tag !== "option" && !el.children.length &&
             !el.closest("button,a[href],label,[role=button],[role=link]") &&
             getComputedStyle(el).pointerEvents !== "none" &&
             (getComputedStyle(el).cursor === "pointer" || typeof el.onclick === "function")) {
      role = el.matches("span,a") ? "link" : "button";
      tentative = true;
    }
    if (!role) continue;
    const label = el.labels?.[0]?.innerText || el.placeholder || "";
    (tentative ? probes : nodes).push({bid: el.getAttribute("bid"), role,
      centerCovered: tag === "button" && partlyCovered(el),
      name: role === "combobox" ? label : label || el.innerText || (role === "button" ? el.value : "") || "",
      checked: ["checkbox","radio"].includes(role) ? el.checked : null,
      value: el.options ? el.selectedOptions[0]?.label || "" : (el.value || ""),
      disabled: !!el.disabled || el.matches("[aria-disabled=true]"),
      options: el.options ? [...el.options].map(o => o.label) : []});
  }
  return {nodes, probes, text:document.body.innerText, title:document.title};
}"""


def read_dom(page: Page) -> dict[str, Any]:
    raw: dict[str, Any] = page.evaluate(_READ_DOM)
    probes = raw.pop("probes")
    confirmed = gym_click_refs(page, (node["bid"] for node in probes))
    raw["nodes"].extend({**node, "listener": True} for node in probes if node["bid"] in confirmed)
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
    for item in dom["nodes"]:
        bid = item["bid"]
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
        name = ax.get("name", {}).get("value", "") or ("" if mode == Mode.AX else item["name"])
        el = Element(
            id=len(elements) + 1,
            ref=bid,
            role=role,
            name=compact(name),
            value=compact(str(ax.get("value", {}).get("value", item["value"]))),
            disabled=item["disabled"],
            checked=item["checked"],
            options=item["options"][:75],
            box=box,
            visible=box.on_screen(width, height),
            listener=bool(item.get("listener")),
            center_covered=mode not in {Mode.AX, Mode.VISION} and bool(item.get("centerCovered")),
        )
        elements.append(el)
        if mode != Mode.DOM:
            lines.append(f"[{el.id}] {el.role} {el.name}")
    obs = Observation(
        title=dom["title"],
        url="miniwob://" + task,
        width=width,
        height=height,
        tabs=[Tab(id=1, title=dom["title"], current=True)],
        elements=elements,
        text=dom["text"][:8000] if mode != Mode.AX else "",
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


def respond(**values: Any) -> None:
    print(json.dumps(values, ensure_ascii=False), file=sys.__stdout__, flush=True)


def main() -> None:
    import browsergym.core
    import browsergym.miniwob
    import gymnasium as gym
    from browsergym.core.action.highlevel import HighLevelActionSet

    task, seed, mode_value = sys.argv[1:4]
    if task not in TASKS or not os.environ.get("MINIWOB_URL", "").startswith("file:///"):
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
        base: Any = env.unwrapped
        page = base.page
        goal = raw["goal"]
        obs = observation(raw, read_dom(page), task, mode)
        respond(goal=goal)
        for line in sys.stdin:
            command = json.loads(line)
            op = command["op"]
            if op == "close":
                return
            if op == "observe":
                obs.channels, obs.rationale = choose_channels(
                    mode,
                    goal,
                    obs.elements,
                    obs.text or obs.ax,
                    force=command["force"],
                )
                visual = "vision" in obs.channels
                frame = (
                    render(page, obs, raw, annotate=visual) if visual or command["record"] else ""
                )
                respond(observation=obs.model_dump(mode="json"), frame=frame)
            elif op == "act":
                try:
                    action = Action.model_validate(command["action"])
                    encoded = translate(action, obs)
                    target = obs.element(action.target)
                    if target and target.center_covered and action.tool == Tool.PRESS:
                        current = [
                            node
                            for node in page.evaluate(_READ_DOM)["nodes"]
                            if node["bid"] == target.ref
                            and node["centerCovered"]
                            and not node["disabled"]
                            and compact(node["name"]) == target.name
                        ]
                        if len(current) != 1:
                            raise ValueError("按钮或遮挡状态已变化")
                except ValueError:
                    respond(
                        ok=False,
                        error="不支持该操作或目标编号",
                        reward=0,
                        done=False,
                        changed=False,
                    )
                    continue
                raw, reward, terminated, truncated, _ = env.step(encoded)
                previous = obs.fingerprint
                obs = observation(raw, read_dom(page), task, mode)
                error = bool(raw.get("last_action_error"))
                respond(
                    ok=not error,
                    error="BrowserGym 操作执行失败" if error else "",
                    reward=float(reward),
                    done=bool(terminated or truncated),
                    changed=previous != obs.fingerprint,
                )
    finally:
        env.close()
        # v0.13 keeps a singleton driver outside env.close(). This is a single-use process.
        browsergym.core._get_global_playwright().stop()


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        main()
