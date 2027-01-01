"""Distinguish a repeated local launch from an unrelated listener on the same port."""

from __future__ import annotations

import asyncio
import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import httpx

HOST = "127.0.0.1"
HEADER = "X-WebPilot-Instance"


def _prefix(port: int) -> str:
    # Two unpacked projects may deliberately share an absolute history directory.
    here = Path.cwd().stat()
    return f".workbench-{port}-{here.st_dev:x}-{here.st_ino:x}-"


@contextmanager
def registered(directory: Path, port: int | None) -> Iterator[str | None]:
    """This disposable label is not a credential. No local paths go into the API."""
    if port is None:
        yield None
        return
    label = secrets.token_hex(16)
    try:
        marker = directory / f"{_prefix(port)}{label}.live"
        marker.touch(mode=0o600, exist_ok=False)
    except OSError:
        # A marker is optional. Never break ordinary server startup over it.
        yield None
        return
    try:
        yield label
    finally:
        with suppress(OSError):
            marker.unlink()


def _existing(directory: Path, port: int) -> str | None:
    prefix = _prefix(port)
    return prefix if any(directory.glob(prefix + "*.live")) else None


async def same_dashboard(directory: Path, port: int) -> bool:
    """Probe only when a local instance marker exists. Never send the label."""
    try:
        prefix = await asyncio.to_thread(_existing, directory, port)
        if not prefix:
            return False
        async with (
            asyncio.timeout(1.8),
            httpx.AsyncClient(trust_env=False, follow_redirects=False) as client,
            client.stream("GET", f"http://{HOST}:{port}/api/health") as response,
        ):
            label = response.headers.get(HEADER, "")
            if response.status_code != 200 or not re.fullmatch("[0-9a-f]{32}", label):
                return False
            marker = directory / f"{prefix}{label}.live"
            return await asyncio.to_thread(lambda: marker.is_file() and not marker.is_symlink())
    except (TimeoutError, OSError, httpx.HTTPError):
        return False
