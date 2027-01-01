"""Network boundary for synthetic labs and opt-in, read-only public sites."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from contextlib import suppress
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from playwright.async_api import BrowserContext, Error, Route, WebSocketRoute

from webpilot.config import LAB_ORIGIN
from webpilot.lab.intent import Intent
from webpilot.lab.world import World, asset, render_page

LAB_ASSETS = {
    "app.js": "text/javascript",
    "illustrations.js": "text/javascript",
    "style.css": "text/css",
}
MAX_BYTES = 6 * 1024 * 1024
HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
BLOCKED_HEADERS = {
    "content-encoding",
    "content-length",
    "transfer-encoding",
    "connection",
    "set-cookie",
    "alt-svc",
    "refresh",
    "report-to",
    "reporting-endpoints",
    "nel",
    "content-disposition",
}


class Blocked(ValueError):
    """The requested operation is outside the run's explicit scope."""


def origin(url: str) -> str:
    if re.search(r"[\x00-\x20\\\x7f]", url):
        raise Blocked("网址包含不支持的字符")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if (
            parts.scheme != "https"
            or not HOST.fullmatch(host)
            or ".." in host
            or parts.username is not None
            or parts.password is not None
            or parts.port not in {443, None}
        ):
            raise Blocked("仅允许标准 HTTPS 来源，网址不能包含凭证或自定义端口")
        return "https://" + host
    except Blocked:
        raise
    except ValueError as exc:
        raise Blocked("无效的 HTTPS 地址") from exc


def safe_url(url: str) -> str:
    """Keep navigation evidence but drop fragments, credentials and external query strings."""
    try:
        parts = urlsplit(url)
        base = origin(url)
    except ValueError:
        return ""
    return urlunsplit(
        ("https", base[8:], parts.path, parts.query if base == LAB_ORIGIN else "", "")
    )


async def resolve_public(host: str, *, trust_fake_ip: bool = False) -> str:
    """Pin a resolved address. Only trust synthetic proxy answers when opted in."""
    try:
        entries = await asyncio.get_running_loop().getaddrinfo(
            host,
            443,
            family=socket.AF_INET if trust_fake_ip else socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
        addresses = [ipaddress.ip_address(str(info[4][0])) for info in entries]
    except (ValueError, OSError) as exc:
        raise Blocked("站点域名无法解析") from exc
    if (
        trust_fake_ip
        and addresses
        and re.search("[a-z]", host)
        and "." in host
        and all(ip in ipaddress.ip_network("198.18.0.0/16") for ip in addresses)
    ):
        return str(addresses[0])
    if not addresses or any(
        not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified
        for ip in addresses
    ):
        raise Blocked("站点来源必须解析至公网地址")
    return str(min(addresses, key=lambda ip: ip.version))


class Network:
    """Every HTTP request is fulfilled here. Chromium never follows an unchecked request."""

    def __init__(
        self,
        world: World | None,
        origins: tuple[str, ...] = (),
        *,
        trust_fake_ip: bool = False,
        lookup: Intent | None = None,
    ) -> None:
        self.trust_fake_ip = trust_fake_ip
        self.world = world
        self.allowed = {LAB_ORIGIN} if world else set()
        if world is None:
            for value in origins:
                item = origin(value)
                if value.rstrip("/").lower() != item or item == LAB_ORIGIN:
                    raise Blocked("允许列表仅能包含完整来源，例如 https://example.org")
                self.allowed.add(item)
        self._lab_page = render_page(world) if world else b""
        self._delivery: dict[str, str] = {}
        if world and lookup and lookup.kind == "order":
            with suppress(StopIteration):
                order = world.order(lookup.order)
                self._delivery = order.model_dump(include={"number", *lookup.delivery})
        self._addresses: dict[str, str] = {}
        self._clients: dict[str, httpx.AsyncClient] = {}
        self.denied = 0

    def require(self, url: str) -> str:
        item = origin(url)
        if item not in self.allowed:
            raise Blocked("网址超出允许的来源范围")
        return item

    async def install(self, context: BrowserContext, start_url: str) -> None:
        self.require(start_url)
        if self.world is None:
            for item in self.allowed:
                self._addresses[item] = await resolve_public(
                    item[8:], trust_fake_ip=self.trust_fake_ip
                )
                # One connection pool per hostname, even for hosts sharing an IP.
                self._clients[item] = httpx.AsyncClient(
                    timeout=12.0,
                    trust_env=False,
                    follow_redirects=False,
                )
        await context.route("**/*", self._handle)
        await context.route_web_socket("**/*", self._deny_socket)

    async def close(self) -> None:
        for client in self._clients.values():
            await client.aclose()
        self._clients.clear()

    async def _deny_socket(self, route: WebSocketRoute) -> None:
        self.denied += 1
        with suppress(Error):
            await route.close(code=1008, reason="WebPilot scope")

    async def _handle(self, route: Route) -> None:
        try:
            request = route.request
            item = self.require(request.url)
            if request.method not in {"GET", "HEAD"}:
                raise Blocked("只读模式限制了请求方法")
            if self.world:
                await self._lab(route)
            else:
                await self._remote(route, item)
        except (Blocked, httpx.HTTPError, OSError, Error, ValueError, UnicodeError):
            self.denied += 1
            with suppress(Error):
                await route.abort("blockedbyclient")

    async def _lab(self, route: Route) -> None:
        path = urlsplit(route.request.url).path.lstrip("/")
        if path == "delivery" and route.request.resource_type == "fetch":
            number = route.request.headers.get("x-order-number", "")
            matched = number and number == self._delivery.get("number")
            await route.fulfill(
                json=self._delivery if matched else {},
                headers={"Cache-Control": "no-store"},
            )
        elif path in LAB_ASSETS:
            await route.fulfill(body=asset(path), content_type=LAB_ASSETS[path] + "; charset=utf-8")
        elif route.request.resource_type == "document":
            await route.fulfill(
                body=self._lab_page,
                content_type="text/html; charset=utf-8",
                headers={
                    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src data: 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
                },
            )
        else:
            await route.fulfill(status=404, body="")

    async def _remote(self, route: Route, item: str) -> None:
        request = route.request
        if request.resource_type not in {
            "document",
            "script",
            "stylesheet",
            "image",
            "font",
            "xhr",
            "fetch",
        }:
            raise Blocked("请求类型不在允许范围")
        name = item[8:]
        target = httpx.URL(request.url).copy_with(host=self._addresses[item])
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() in {"user-agent", "accept", "accept-language"}
        }
        headers.update({"host": name, "accept-encoding": "identity"})
        # Building each request separately keeps the shared connection pool but
        # does not merge cookies saved internally by HTTPX on previous replies.
        outbound = httpx.Request(
            request.method,
            target,
            headers=headers,
            extensions={"sni_hostname": name},
        )
        response = await self._clients[item].send(outbound, stream=True, follow_redirects=False)
        try:
            if response.headers.get("content-encoding", "identity") != "identity":
                raise Blocked("仅接受未压缩的站点资源")
            if "location" in response.headers:
                self.require(urljoin(request.url, response.headers["location"]))
            if "attachment" in response.headers.get("content-disposition", "").lower():
                raise Blocked("禁止下载附件")
            data = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if len(data) + len(chunk) > MAX_BYTES:
                    raise Blocked("站点资源超过大小限制")
                data.extend(chunk)
            clean = {k: v for k, v in response.headers.items() if k.lower() not in BLOCKED_HEADERS}
            await route.fulfill(status=response.status_code, headers=clean, body=bytes(data))
        finally:
            await response.aclose()
