"""Credential-free model discovery shared by doctor, the launcher and the dashboard."""

from __future__ import annotations

from typing import Literal

import httpx

from webpilot.config import ModelConfig

ModelStatus = Literal[
    "online", "offline", "loading", "configured", "mismatch", "unauthorized", "invalid"
]


async def inspect_models(
    client: httpx.AsyncClient, model: str, *, has_key: bool = False
) -> ModelStatus:
    """Inspect an OpenAI-style /models response without starting a completion.

    An engine that only implements chat can still be used. In that case report an
    unconfirmed configuration and let the user explicitly try the model.
    """
    try:
        response = await client.get("models", follow_redirects=False)
    except httpx.HTTPError:
        return "offline"
    if response.status_code == 503:
        return "loading"
    if response.status_code in (401, 403):
        return "configured" if has_key else "unauthorized"
    if response.status_code in (404, 405, 501):
        return "configured"
    if response.status_code != 200:
        return "offline"
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return "invalid"
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return "invalid"
    ids = [
        row["id"]
        for row in body["data"]
        if isinstance(row, dict) and isinstance(row.get("id"), str)
    ]
    return "online" if model in ids else "mismatch"


async def model_status(config: ModelConfig) -> ModelStatus:
    if not config.local:
        return "configured"
    async with httpx.AsyncClient(
        base_url=config.base_url.rstrip("/") + "/", timeout=1.5, trust_env=False
    ) as client:
        return await inspect_models(client, config.model, has_key=bool(config.api_key))
