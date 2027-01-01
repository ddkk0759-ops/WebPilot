"""Keep a small, task-local record of which link panels actually opened."""

from __future__ import annotations

import re
from dataclasses import dataclass

from webpilot.models import Element, Observation

_FIND_LINK = re.compile(
    r"(?:Switch between the tabs to |Expand the sections below, to )"
    r'find and click on the link "([^"\r\n]{1,80})"\.'
)


@dataclass(frozen=True, slots=True)
class PanelChoice:
    message: str
    target: Element | None = None


def panel_headings(obs: Observation) -> list[Element]:
    if (
        not obs.url.startswith("miniwob://")
        or "dom" not in obs.channels
        or obs.modal
        or obs.truncated
        or obs.unnumbered
        or any(el.disabled or el.sensitive or not el.visible or not el.name for el in obs.elements)
        or len({el.id for el in obs.elements}) != len(obs.elements)
    ):
        return []
    tabs = [el for el in obs.elements if el.role == "tab" and el.panel_active is not None]
    links = [el for el in obs.elements if el.role == "link" and el.panel_active is None]
    if (
        len(tabs) + len(links) != len(obs.elements)
        or not 2 <= len(tabs) <= 8
        or len({el.name for el in tabs}) != len(tabs)
        # An open panel with no links could still be loading.
        or sum(bool(el.panel_active) for el in tabs) != int(bool(links))
    ):
        return []
    return tabs


class PanelProgress:
    """Only an observed open panel counts. Never infer a visit from an action."""

    def __init__(self) -> None:
        self._key: tuple[str, tuple[str, ...]] | None = None
        self._seen: set[str] = set()

    def observe(self, obs: Observation) -> None:
        tabs = panel_headings(obs)
        key = (obs.url, tuple(tab.name for tab in tabs)) if tabs else None
        if key != self._key:
            self._seen.clear()
            self._key = key
        self._seen.update(tab.name for tab in tabs if tab.panel_active)

    def choose(self, goal: str, obs: Observation) -> PanelChoice | None:
        match = _FIND_LINK.fullmatch(goal)
        if not match or not (tabs := panel_headings(obs)):
            return None
        links = [el for el in obs.elements if el.role == "link" and el.name == match[1]]
        if len(links) > 1:
            return PanelChoice("同名目标链接有多个，无法确定唯一目标，请用 stop 停止。")
        if links:
            link = links[0]
            return PanelChoice(
                f"当前区域已经显示唯一匹配的链接。请直接 click 编号 [{link.id}]。", link
            )
        seen = {tab.name for tab in tabs if tab.panel_active}
        if self._key == (obs.url, tuple(tab.name for tab in tabs)):
            seen.update(self._seen)
        visited = " ".join(f"[{tab.id}]" for tab in tabs if tab.name in seen)
        for tab in tabs:
            if tab.name not in seen:
                return PanelChoice(
                    f"已查看的区域编号为 {visited or '无'}。当前没有目标链接。"
                    f"请 click 编号 [{tab.id}] 查看下一个区域。",
                    tab,
                )
        return PanelChoice("所有区域都已查看，找不到匹配的链接，请用 stop 停止。")
