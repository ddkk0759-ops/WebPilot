"""Confirm a small set of rendered pointer candidates without clicking them.

Only a direct click registration counts. Do not send handlers, source, unrelated
listeners or any debugger access to the planner. An ambiguous ref is not evidence.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterable
from contextlib import suppress
from typing import Any

from playwright import async_api, sync_api

MAX_PROBES = 24


def _refs(values: Iterable[str]) -> list[str]:
    return [s for s in dict.fromkeys(values) if re.fullmatch(r"[A-Za-z0-9]{1,16}", s)][:MAX_PROBES]


def _query(refs: list[str], *, gym: bool) -> dict[str, Any]:
    # Both the attribute and syntax are fixed. Values are validated even when the
    # page supplies an identifier. No event handler or page-provided JS is called.
    attr = "bid" if gym else "data-webpilot-id"
    selectors = [f'[{attr}="{ref}"]' for ref in refs]
    return {
        "expression": json.dumps(selectors)
        + """.map(selector => {
            const found = document.querySelectorAll(selector);
            return found.length === 1 ? found[0] : null;
        })""",
        "returnByValue": False,
        "silent": True,
    }


def _nodes(properties: dict[str, Any], refs: list[str]) -> list[tuple[str, str]]:
    matched = []
    for prop in properties["result"]:
        index, value = prop["name"], prop.get("value", {})
        if index.isdecimal() and int(index) < len(refs) and value.get("subtype") == "node":
            matched.append((refs[int(index)], value["objectId"]))
    return matched


def _click(response: dict[str, Any]) -> bool:
    return any(item.get("type") == "click" for item in response["listeners"])


async def click_refs(page: async_api.Page, values: Iterable[str]) -> set[str]:
    refs = _refs(values)
    if not refs:
        return set()
    session = None
    try:
        session = await page.context.new_cdp_session(page)
        result = await session.send("Runtime.evaluate", _query(refs, gym=False))
        group = result["result"].get("objectId")
        if not group or "exceptionDetails" in result:
            return set()
        props = await session.send(
            "Runtime.getProperties", {"objectId": group, "ownProperties": True}
        )
        nodes = _nodes(props, refs)
        responses = await asyncio.gather(
            *(
                session.send("DOMDebugger.getEventListeners", {"objectId": handle, "depth": 1})
                for _, handle in nodes
            )
        )
        return {ref for (ref, _), data in zip(nodes, responses, strict=True) if _click(data)}
    except async_api.Error:
        return set()
    finally:
        if session:
            with suppress(async_api.Error):
                await session.detach()


def gym_click_refs(page: sync_api.Page, values: Iterable[str]) -> set[str]:
    """BrowserGym owns a synchronous Playwright instance in its worker process."""
    refs = _refs(values)
    if not refs:
        return set()
    session = None
    try:
        session = page.context.new_cdp_session(page)
        result = session.send("Runtime.evaluate", _query(refs, gym=True))
        group = result["result"].get("objectId")
        if not group or "exceptionDetails" in result:
            return set()
        props = session.send("Runtime.getProperties", {"objectId": group, "ownProperties": True})
        return {
            ref
            for ref, handle in _nodes(props, refs)
            if _click(
                session.send("DOMDebugger.getEventListeners", {"objectId": handle, "depth": 1})
            )
        }
    except sync_api.Error:
        return set()
    finally:
        if session:
            with suppress(sync_api.Error):
                session.detach()
