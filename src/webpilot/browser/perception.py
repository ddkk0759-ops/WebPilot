"""Ground numbered controls in the DOM and Playwright's accessibility tree."""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from playwright.async_api import Page

from webpilot.browser.fields import FieldProbe
from webpilot.browser.listeners import MAX_PROBES, click_refs
from webpilot.browser.network import Blocked, safe_url
from webpilot.browser.vision import requested_color, selected_color
from webpilot.models import Box, Element, Mode, Observation, Tab, UnnumberedLabel

COLLECT = Path(__file__).with_name("collect.js").read_text("utf-8")
_FIELD = Path(__file__).with_name("field.js").read_text("utf-8")
# Bundle only the two static functions. Field names and values travel as data.
_COLLECT_FIELD = f"args => ({COLLECT})({{...args, readField: ({_FIELD})}})"
MAX_ELEMENTS = 180
AX_CONTROLS = frozenset(
    [
        "button",
        "link",
        "textbox",
        "searchbox",
        "combobox",
        "checkbox",
        "radio",
        "switch",
        "slider",
        "tab",
        "spinbutton",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "treeitem",
    ]
)
AX_GROUPS = {"article", "listitem", "row", "group"}
VISUAL = re.compile(
    r"色样|色块|配色|哪个颜色|哪种颜色|图案|图标|画布|形状|图片中|"
    r"\b(?:swatches?|colou?rs?|icons?|canvas|shapes?)\b",
    re.I,
)
CHOICE = re.compile(r"^(?:色样|样式|选项|option|swatch)?\s*#?\d+$", re.I)
RECT = tuple[int, int, int, int]


def compact(text: str, length: int = 160) -> str:
    return " ".join(text.split())[:length]


def _rect(box: dict[str, float]) -> RECT:
    return (round(box["x"]), round(box["y"]), round(box["width"]), round(box["height"]))


def _flatten(node: str | dict[str, Any], limit: int = 115) -> str:
    if isinstance(node, str):
        return node[:limit]
    role = node.get("role", "")
    # Never serialize the accessibility tree's raw text for editable controls.
    if role in {"textbox", "searchbox", "spinbutton", "combobox"}:
        return str(node.get("name", ""))[:limit]
    parts = [str(node.get("name", "")), str(node.get("text", ""))]
    for item in node.get("children", []):
        if sum(map(len, parts)) > limit:
            break
        parts.append(_flatten(item, limit))
    return compact(" ".join(dict.fromkeys(parts)), limit)


def _normalize_href(href: str) -> str:
    return safe_url(href) if href.startswith("https://") else ""


def dom_elements(raw: dict[str, Any]) -> list[Element]:
    elements: list[Element] = []
    for node in raw["elements"]:
        data = dict(node)
        data.update(
            id=len(elements) + 1, ref="dom:" + node["ref"], href=_normalize_href(node["href"])
        )
        elements.append(Element.model_validate(data))
    return elements


def _distance(box: dict[str, float], width: int, height: int) -> float:
    left, top, w, h = _rect(box)
    return max(0, top - height + 1, 1 - top - h) + max(0, left - width + 1, 1 - left - w)


def _nearby_controls(
    tree: list[Any], width: int, height: int, limit: int = MAX_ELEMENTS
) -> set[str] | None:
    """Choose before truncating. The accessibility tree can include DOM-less controls."""
    candidates: list[tuple[float, str]] = []
    pending = list(reversed(tree))
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        if node.get("role") in AX_CONTROLS and node.get("box") and node.get("ref"):
            candidates.append((_distance(node["box"], width, height), str(node["ref"])))
        else:
            pending.extend(reversed(node.get("children", [])))
    if len(candidates) <= limit:
        return None
    return {ref for _, ref in sorted(candidates, key=lambda x: x[0])[:limit]}


def merge_ax(tree: list[Any], dom: dict[str, Any], *, ax_only: bool) -> tuple[list[Element], str]:
    """Associate semantics with rendered boxes. Never guess between overlapping DOM nodes."""
    by_rect: dict[RECT, list[dict[str, Any]]] = {}
    for node in dom["elements"]:
        if node.get("scroll"):
            continue
        by_rect.setdefault(_rect(node["box"]), []).append(node)
    elements: list[Element] = []
    lines: list[str] = []
    focus: list[str] = []
    matched: set[str] = set()
    width, height = dom.get("width", 1100), dom.get("height", 720)
    reserved = (
        sum(bool(node.get("listener") or node.get("scroll")) for node in dom["elements"])
        if not ax_only
        else 0
    )
    nearby = _nearby_controls(tree, width, height, max(0, MAX_ELEMENTS - reserved))
    if nearby is not None:
        dom["truncated"] = True

    def walk(item: str | dict[str, Any], context: str = "", parent_visible: bool = False) -> None:
        if isinstance(item, str):
            if item.strip():
                lines.append(compact(item, 300))
                if parent_visible:
                    focus.append(lines[-1])
            return
        role = str(item.get("role", ""))
        name = compact(str(item.get("name", "")))
        text = compact(str(item.get("text", "")), 320)
        ref = str(item.get("ref", ""))
        bounds = item.get("box")
        if role in AX_GROUPS:
            context = name or _flatten(item)
        if role in AX_CONTROLS and ref and bounds and len(elements) < MAX_ELEMENTS:
            if nearby is not None and ref not in nearby:
                return
            candidates = by_rect.get(_rect(bounds), [])
            node = candidates[0] if len(candidates) == 1 else {}
            if node:
                matched.add(node["ref"])
            if dom["modal"] and not node:
                return
            options = [
                str(c.get("name", ""))
                for c in item.get("children", [])
                if isinstance(c, dict) and c.get("role") == "option"
            ][:50]
            selected = next(
                (
                    str(c.get("name", ""))
                    for c in item.get("children", [])
                    if isinstance(c, dict) and c.get("selected")
                ),
                "",
            )
            private = bool(node.get("sensitive")) or (
                not node and role in {"textbox", "searchbox", "spinbutton"}
            )
            value = str(node.get("value", selected))
            checked = item.get("checked", item.get("pressed", node.get("checked")))
            if role in {"radio", "checkbox", "switch"} and checked is None:
                checked = False
            if not isinstance(checked, bool):
                checked = None
            el = Element(
                id=len(elements) + 1,
                ref="ax:" + ref,
                role=role,
                name="受限字段" if private else name or ("" if ax_only else node.get("name", "")),
                text="" if private or ax_only else node.get("text", ""),
                context=context if ax_only else node.get("context") or context,
                box=Box.model_validate(bounds),
                sensitive=private,
                visible=bool(node.get("visible", True)),
                popup=not ax_only and bool(node.get("popup")),
                disabled=private or bool(item.get("disabled") or node.get("disabled")),
                checked=checked,
                options=options or node.get("options", []),
                value="" if private else value,
                href=_normalize_href(node.get("href", "")),
            )
            elements.append(el)
            # Keep the tree compact. The actionable table carries attributes and options.
            lines.append(f"[{el.id}] {el.role} {el.name}")
            if role == "link" and context and context != name:
                lines.append(context)
            return
        if role not in AX_CONTROLS and role not in {"option", "img", "contentinfo"}:
            visible = _distance(bounds, width, height) == 0 if bounds else parent_visible
            content = compact(f"{name} {text}", 320)
            if content:
                lines.append(f"{role}: {content}" if role not in {"generic", "text"} else content)
                if visible:
                    focus.append(lines[-1])
            for child in item.get("children", []):
                walk(child, context, visible)

    for root in tree:
        walk(root)
    if not ax_only:
        for el in sorted(dom_elements(dom), key=lambda e: not (e.listener or e.scroll)):
            if el.ref[4:] not in matched and len(elements) < MAX_ELEMENTS:
                el.id = len(elements) + 1
                elements.append(el)
    text = "\n".join(lines)
    if focus and (nearby is not None or (len(text) > 2400 and dom.get("scroll"))):
        text = "\n".join(focus)[:4500] + "\n" + text
    if len(text) > 24000:
        dom["truncated"] = True
    return elements, text[:24000]


def choose_channels(
    mode: Mode,
    goal: str,
    elements: list[Element],
    text: str,
    *,
    canvas: bool = False,
    force: bool = False,
    resolved: frozenset[int] = frozenset(),
) -> tuple[list[str], str]:
    if mode == Mode.DOM:
        return ["dom"], "对照组仅使用 DOM"
    if mode == Mode.AX:
        return ["ax"], "对照组仅使用可访问性树"
    if mode == Mode.VISION:
        return ["vision"], "仅向模型提供带编号的页面截图"
    if mode == Mode.FUSION:
        return ["dom", "ax", "vision"], "对照组始终融合三种输入"
    tags = ["dom", "ax"]
    visual = [*tags, "vision"]
    if force:
        return visual, "上一步遇到歧义，补充截图"
    if canvas:
        return visual, "可见画布需要视觉信息"
    controls = [el for el in elements if el.visible and not el.disabled]
    names = Counter(el.name for el in controls)
    wanted, chosen = requested_color(goal), selected_color(text)
    if wanted and chosen and wanted != chosen and any(CHOICE.fullmatch(e.name) for e in controls):
        return visual, "已选颜色与目标不同，需要重新检查色样"
    if (
        sum(not el.name or bool(CHOICE.fullmatch(el.name)) for el in controls) >= 2
        and VISUAL.search(goal + "\n" + text)
        and "已选" not in text
    ):
        return visual, "相似选项只能通过外观区分"
    if not controls and len(text.strip()) < 35:
        return visual, "页面文字和可用控件不足"
    repeated = {c.id for c in controls if c.name and names[c.name] >= 3}
    if (
        repeated
        and repeated == resolved
        and not names[""]
        and not VISUAL.search(goal)
        and not wanted
        and not re.search(r"颜色|外观|截图|左侧|右侧|左边|右边|上方|下方|图片|标志", goal)
    ):
        return tags, "同名入口已由目标所在行和可见文字区分"
    if names[""] >= 2 or repeated:
        return visual, "存在多个无标签或同名控件"
    return tags, "结构和可访问性语义足以定位控件"


def fingerprint(obs: Observation) -> str:
    """Normalize transient ids and geometry but retain form state and active tab."""
    state = (
        obs.url,
        obs.title,
        obs.text,
        obs.ax,
        obs.scroll_y,
        tuple((t.title, t.current) for t in obs.tabs),
        tuple((e.signature, e.scroll or e.value, e.checked, e.disabled) for e in obs.elements),
    )
    material: tuple[object, ...] = (state, obs.aligned_fields) if obs.aligned_fields else state
    if obs.grid_shapes:
        material = (material, tuple((g.rows, g.columns) for g in obs.grid_shapes))
    if obs.form_rows:
        material = (material, obs.form_rows)
    if any(e.panel_active is not None for e in obs.elements):
        material = (material, tuple(e.panel_active for e in obs.elements))
    return hashlib.blake2s(repr(material).encode(), digest_size=12).hexdigest()


# Goal matching is local. The page receives only opaque numeric references.
# Ordinary labels are not given data attributes unless selected for confirmation.
_BIND_LABELS = r"""values => {
  const ids = new Set(values), refs = globalThis.__webpilotRefs;
  if (!(refs instanceof WeakMap)) return [];
  const scope = document.querySelector("dialog[open], [role=dialog][aria-modal=true]") || document.body;
  const walker = document.createTreeWalker(scope, NodeFilter.SHOW_ELEMENT);
  let remaining = 1600;
  const result = [];
  while (remaining-- && ids.size && walker.nextNode()) {
    const node = walker.currentNode, ref = refs.get(node);
    if (!ids.has(ref)) continue;
    if (node.getAttribute("data-webpilot-id") !== ref) node.setAttribute("data-webpilot-id", ref);
    ids.delete(ref);
    result.push(ref);
  }
  return result;
}"""


def _row_probes(raw: dict[str, Any]) -> set[str]:
    """Identify plain labels that repeat an enabled action on a different row.

    A user asking when a ferry leaves need not know the site's wording for
    viewing a timetable. Only consider excerpts that passed the visibility checks.
    """
    if not raw.get("rows") or raw["truncated"]:
        return set()
    enabled = {
        el["name"]
        for el in raw["elements"]
        if el["role"] in {"link", "button"}
        and el["visible"]
        and not el["sensitive"]
        and not el["disabled"]
        and el["context"]
    }
    return {r["ref"] for r in raw["rows"] if r["name"] in enabled}


async def _select_probes(page: Page, raw: dict[str, Any], goal: str) -> list[str]:
    """Prioritize exact goal labels and use spare capacity for repeated row labels."""
    target = compact(goal, 1200).casefold()
    priority: list[str] = []
    other: list[str] = []
    repeated: list[str] = []
    peers = _row_probes(raw) if target else set()
    plain: set[str] = set()
    for node in raw["probes"]:
        text_only = node.pop("textOnly", False)
        label = node["name"].casefold()
        if len(label) >= 2 and label in target:
            priority.append(node["ref"])
            if text_only:
                plain.add(node["ref"])
        elif not text_only:
            other.append(node["ref"])
        elif node["ref"] in peers:
            repeated.append(node["ref"])
            plain.add(node["ref"])
    selected = (priority + other + repeated)[:MAX_PROBES]
    deferred = [value for value in selected if value in plain]
    if deferred:
        bound = set(await page.evaluate(_BIND_LABELS, deferred))
        selected = [value for value in selected if value not in plain or value in bound]
    return selected


def _unmatched_rows(
    raw: dict[str, Any], elements: list[Element], unconfirmed: set[str]
) -> list[UnnumberedLabel]:
    """Keep row attribution without turning text into an actionable element.

    A missing listener is inconclusive (e.g. event delegation). Report only that
    the label received no number in this observation, never a business outcome.
    """
    if not unconfirmed or raw.get("truncated") or not raw.get("rows"):
        return []
    enabled = [
        el
        for el in elements
        if el.visible and not el.disabled and not el.sensitive and el.role in {"button", "link"}
    ]
    observed: list[UnnumberedLabel] = []
    for item in raw["rows"]:
        if item["ref"] not in unconfirmed:
            continue
        peers = [el for el in enabled if el.name == item["name"] and el.context]
        if not peers or any(
            el.ref == item["ref"] or compact(item["row"], 145) == el.context for el in peers
        ):
            continue
        label = UnnumberedLabel(name=item["name"], row=item["row"])
        if label not in observed:
            observed.append(label)
            if len(observed) >= 6:
                break
    return observed


async def read_page(
    page: Page, mode: Mode, tabs: list[Tab], *, goal: str = ""
) -> tuple[Observation, bool]:
    """Public page-only read, also used by archived measurement scripts."""
    return await read_observation(page, mode, tabs, goal=goal, field=None)


async def read_observation(
    page: Page,
    mode: Mode,
    tabs: list[Tab],
    *,
    goal: str,
    field: FieldProbe | None,
) -> tuple[Observation, bool]:
    match_goal = goal if mode in {Mode.AUTO, Mode.FUSION} else ""
    raw = await page.evaluate(
        _COLLECT_FIELD if field or match_goal else COLLECT,
        {
            "query": field.parameters() if field else None,
            "assignRefs": mode != Mode.AX,
            "maxElements": MAX_ELEMENTS,
            "maxProbes": MAX_PROBES * 4
            if match_goal
            else (MAX_PROBES if mode in {Mode.AUTO, Mode.FUSION, Mode.VISION} else 0),
            "maxLabels": 72 if match_goal else 0,
        },
    )
    if raw["private"]:
        # Avoid leaking passwords or payment data through ARIA text or pixels.
        raise Blocked("页面包含受限的账号、支付或私密字段，已停止观察")
    unconfirmed: set[str] = set()
    if mode == Mode.DOM:
        elements, ax = dom_elements(raw), ""
    else:
        probes = raw.get("probes", [])
        values = await _select_probes(page, raw, match_goal) if probes else []
        # Only after references are bound. These independent, read-only queries
        # can overlap even though the browser actions themselves are serialized.
        if values:
            tree, confirmed = await asyncio.gather(
                page.aria_snapshot_json(mode="ai", boxes=True, depth=35),
                click_refs(page, values),
            )
        else:
            tree = await page.aria_snapshot_json(mode="ai", boxes=True, depth=35)
            confirmed = set()
        if match_goal:
            unconfirmed = set(values) - confirmed
        for node in probes:
            if node["ref"] in confirmed:
                node["listener"] = True
                raw["elements"].append(node)
        elements, ax = merge_ax(tree, raw, ax_only=mode == Mode.AX)
    for e in elements:
        e.visible = bool(e.visible and e.box and e.box.on_screen(raw["width"], raw["height"]))
    if (
        await page.evaluate("() => String(performance.timeOrigin) + location.href")
        != raw["key"] + raw["url"]
    ):
        raise PageChanged("读取期间页面发生跳转")
    obs = Observation(
        url=safe_url(raw["url"]),
        title=raw["title"],
        tabs=tabs,
        elements=elements,
        unnumbered=_unmatched_rows(raw, elements, unconfirmed),
        aligned_fields=raw.get("aligned", 0),
        grid_shapes=raw.get("grid", []),
        text=raw["text"] if mode != Mode.AX else "",
        ax=ax,
        page_key=raw["key"] + raw["url"],
        width=raw["width"],
        height=raw["height"],
        scroll_y=raw["scroll"],
        document_height=raw["full"],
        truncated=raw["truncated"],
        modal=bool(raw["modal"]),
    )
    obs.fingerprint = fingerprint(obs)
    if field:
        field.observation = obs
        field.sample = raw["field"]
    return obs, bool(raw["canvas"])


class PageChanged(RuntimeError):
    """The browser switched document while an observation was being collected."""


_MARK = r"""marks => {
  const overlay = document.createElement("div");
  overlay.id = "__webpilot_marks";
  overlay.setAttribute("aria-hidden", "true");
  const shadow = overlay.attachShadow({mode: "closed"});
  overlay.style.cssText = "position:fixed;inset:0;z-index:2147483647;pointer-events:none";
  for (const {id, box, scroll} of marks) {
    const el = document.createElement("div");
    const left = Math.max(0, Math.min(innerWidth - 24, box.x - 6));
    const top = Math.max(0, Math.min(innerHeight - 20, box.y - 11));
    el.style.cssText = "position:absolute;padding:2px 5px;font:700 13px/15px monospace;color:white;background:#172bcc;border:1px solid white;border-radius:5px;box-shadow:0 1px 3px #0004";
    el.style.left = left + "px"; el.style.top = top + "px"; el.textContent = id;
    if (scroll) {
      el.style.left = Math.max(0, Math.min(innerWidth - 44, box.x + box.width - 42)) + "px";
      el.style.background = "#006457";
      el.textContent = id + " ↕";
    }
    shadow.appendChild(el);
  }
  (document.querySelector("dialog[open]") || document.body).appendChild(overlay);
  return overlay;
}"""


async def screenshot(page: Page, elements: Iterable[Element], *, numbered: bool) -> bytes:
    handle = None
    if numbered:
        marks = [
            {"id": e.id, "box": e.box.model_dump(), "scroll": bool(e.scroll)}
            for e in elements
            if e.visible and e.box and not e.disabled
        ]
        handle = await page.evaluate_handle(_MARK, marks)
    try:
        return await page.screenshot(
            type="jpeg",
            quality=84,
            scale="css",
            animations="disabled",
            timeout=3500,
            mask=[page.locator("input[type=password],input[autocomplete^='cc-'],[data-private]")],
        )
    finally:
        if handle:
            await handle.evaluate("node => node.remove()")
            await handle.dispose()
