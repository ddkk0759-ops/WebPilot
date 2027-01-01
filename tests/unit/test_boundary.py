"""Offline tests of allowlisting and read-only delivery. All network I/O is simulated."""

import asyncio
import os
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from webpilot.browser import network
from webpilot.browser.network import Blocked, Network, origin, resolve_public, safe_url
from webpilot.browser.session import RelocationError, enforce_action, resolve_target
from webpilot.config import LAB_ORIGIN, ModelConfig, Settings
from webpilot.lab.world import make_world
from webpilot.models import Action, Element, RunRequest

SITE = "https://webpilot.invalid"
PATH = SITE + "/test?term=outdoors"


@pytest.mark.parametrize(
    "url",
    [
        "http://webpilot.invalid/",
        "https://a:b@webpilot.invalid",
        "https://webpilot.invalid:8080/",
        "https://webpilot.invalid:invalid/",
        "https://webpilot..invalid",
        "https://webpilot.invalid\\test",
        "https://webpilot.invalid/a b",
        "file:///tmp/example",
        "javascript:void(0)",
        "relative/path",
        "https://webpilot.invalid:65536",
        "https://[invalid",
        "https://webpilot.invalid/\n",
    ],
)
def test_invalid_origins_fail_closed(url):
    with pytest.raises(Blocked):
        origin(url)
    assert safe_url(url) == ""


def test_allowlist_is_exact_and_queries_are_removed_from_external_evidence():
    gate = Network(None, (SITE + "/",))
    assert gate.require("https://WebPilot.invalid:443/test") == SITE
    assert safe_url(PATH + "#top") == SITE + "/test"
    assert safe_url(LAB_ORIGIN + "/?q=camp#top") == LAB_ORIGIN + "/?q=camp"
    for url in [SITE + ".other.invalid/", LAB_ORIGIN, "https://other.invalid/"]:
        with pytest.raises(Blocked):
            gate.require(url)
    for name in (SITE + "/path", SITE + "?q=value", LAB_ORIGIN):
        with pytest.raises(Blocked):
            Network(None, (name,))
    lab = Network(make_world(42), (SITE,))
    assert lab.allowed == {LAB_ORIGIN}
    with pytest.raises(Blocked):
        lab.require(SITE)


def mock_dns(monkeypatch, *addresses):
    async def getaddrinfo(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in addresses]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo)


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "::1",
        "192.168.1.8",
        "10.0.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "198.18.0.5",
        "224.0.0.1",
        "fd00::2",
        "2001:db8::a",
        "invalid",
    ],
)
async def test_mixed_or_nonpublic_dns_is_rejected(monkeypatch, ip):
    mock_dns(monkeypatch, "1.1.1.1", ip)
    with pytest.raises(Blocked):
        await resolve_public("webpilot.invalid")


async def test_fake_ip_requires_named_opt_in_and_only_that_address_family(monkeypatch):
    mock_dns(monkeypatch, "198.18.1.1", "198.18.2.3")
    assert await resolve_public("webpilot.invalid", trust_fake_ip=True) == "198.18.1.1"
    with pytest.raises(Blocked):
        await resolve_public("198.18.1.1", trust_fake_ip=True)
    mock_dns(monkeypatch, "198.18.1.1", "10.0.0.1")
    with pytest.raises(Blocked):
        await resolve_public("webpilot.invalid", trust_fake_ip=True)
    mock_dns(monkeypatch)
    with pytest.raises(Blocked):
        await resolve_public("webpilot.invalid")


def route(url=PATH, method="GET", resource="document"):
    return SimpleNamespace(
        request=SimpleNamespace(
            url=url,
            method=method,
            resource_type=resource,
            headers={"cookie": "private", "authorization": "private", "accept": "text/html"},
        ),
        abort=AsyncMock(),
        fulfill=AsyncMock(),
    )


async def test_http_transport_pins_target_preserves_sni_and_strips_credentials(monkeypatch):
    mock_dns(monkeypatch, "1.1.1.1", "8.8.8.8")
    gate = Network(None, (SITE,))
    context = SimpleNamespace(route=AsyncMock(), route_web_socket=AsyncMock())
    await gate.install(context, PATH)
    context.route.assert_awaited_once()
    context.route_web_socket.assert_awaited_once()

    def respond(request):
        assert request.url.host == "1.1.1.1"
        assert request.extensions["sni_hostname"] == request.headers["host"] == "webpilot.invalid"
        assert request.url.query == b"term=outdoors"
        assert "cookie" not in request.headers and "authorization" not in request.headers
        return httpx.Response(
            200,
            headers={
                "content-type": "text/html",
                "set-cookie": "servercookie=one; Path=/; Secure",
                "alt-svc": "disabled",
                "refresh": "2",
                "report-to": "test",
                "content-disposition": "inline",
            },
            content=b"page",
        )

    await gate._clients[SITE].aclose()
    gate._clients[SITE] = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    try:
        item = route()
        await gate._handle(item)
        item.abort.assert_not_called()
        item.fulfill.assert_awaited_once_with(
            body=b"page", status=200, headers={"content-type": "text/html"}
        )
        # A new browser request should never inherit HTTPX's previous response cookie.
        followup = route()
        await gate._handle(followup)
        followup.fulfill.assert_awaited_once()
        assert gate.denied == 0
    finally:
        await gate.close()
    assert gate._clients == {}


async def test_route_restrictions_and_response_limits(monkeypatch):
    gate = Network(None, (SITE,))
    gate._addresses[SITE] = "1.1.1.1"
    monkeypatch.setattr(network, "MAX_BYTES", 32)
    responses = iter(
        [
            httpx.Response(301, headers={"location": "https://unlisted.invalid/"}),
            httpx.Response(200, headers={"content-disposition": "attachment"}),
            httpx.Response(200, headers={"content-encoding": "unknown"}),
            httpx.Response(200, content=b"0" * 33),
        ]
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: next(responses))
    ) as client:
        gate._clients[SITE] = client
        items = [
            route(method="POST"),
            route(resource="eventsource"),
            route(url="https://unlisted.invalid"),
            *(route() for _ in range(4)),
        ]
        for item in items:
            await gate._handle(item)
            item.abort.assert_awaited_once_with("blockedbyclient")
            item.fulfill.assert_not_called()
    socket_route = SimpleNamespace(close=AsyncMock())
    await gate._deny_socket(socket_route)
    socket_route.close.assert_awaited_once()
    assert gate.denied == len(items) + 1


def test_relocation_requires_one_unambiguous_semantic_match():
    item = Element(id=1, name="查看", role="link", href=SITE, ref="dom:1")
    new = item.model_copy(update={"id": 4, "ref": "dom:4"})
    wrong = item.model_copy(update={"name": "其他"})
    assert resolve_target(item, [wrong, new]) == (new, True)
    assert resolve_target(item, [item, new]) == (item, False)
    for candidates in [[], [wrong], [new, new.model_copy(update={"id": 9, "ref": "dom:9"})]]:
        with pytest.raises(RelocationError):
            resolve_target(item, candidates)


def test_high_impact_and_sensitive_controls_are_not_actionable():
    target = Element(id=1, name="查看", role="button")
    click = Action(tool="click", target=1)
    for label in ["确认付款", "Delete", "Place order", "下载文件", "log in"]:
        with pytest.raises(Blocked):
            enforce_action(click, target.model_copy(update={"name": label}), True)
    with pytest.raises(Blocked):
        enforce_action(click, target.model_copy(update={"sensitive": True}), False)
    with pytest.raises(RelocationError):
        enforce_action(click, target.model_copy(update={"disabled": True}), False)
    with pytest.raises(Blocked):
        enforce_action(Action(tool="press", target=1, value="Enter"), target, True)
    enforce_action(
        Action(tool="press", target=1, value="Enter"), Element(id=1, role="searchbox"), True
    )
    for action in [
        Action(tool="fill", target=1, value="abc"),
        Action(tool="check", target=1),
        Action(tool="select", target=1, value="3"),
    ]:
        with pytest.raises(RelocationError):
            enforce_action(action, target, False)


@pytest.mark.parametrize(
    "cfg",
    [
        {"base_url": "http://webpilot.invalid/v1"},
        {"base_url": SITE + "/?secret=x"},
        {"base_url": "https://token@webpilot.invalid/v1"},
        {"input_price": 1},
        {"max_output": 0},
    ],
)
def test_model_configuration_requires_valid_endpoint_and_complete_rates(cfg):
    with pytest.raises(ValidationError):
        ModelConfig(**cfg)


def test_remote_models_require_server_opt_in_and_secrets_are_hidden(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("WEBPILOT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("WEBPILOT_BASE_URL", SITE + "/v1")
    monkeypatch.setenv("WEBPILOT_API_KEY", "demo-secret")
    settings = Settings.load(tmp_path / ".env")
    assert not settings.enable_web_model and not settings.model.local
    assert not Settings(model=settings.model).enable_web_model
    assert Settings(model=settings.model, enable_web_model=True).enable_web_model
    assert "demo-secret" not in settings.model_dump_json() + repr(settings)
    monkeypatch.setenv("WEBPILOT_WEB_MODEL", "1")
    assert Settings.load(tmp_path / ".env").enable_web_model
    with pytest.raises(ValidationError):
        RunRequest(goal="test", start_url=SITE, policy="local")
    with pytest.raises(ValidationError):
        RunRequest(goal="test", api_key="cannot set server config")
