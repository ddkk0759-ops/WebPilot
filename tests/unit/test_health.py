"""The local status check must not send user credentials or charge for a test completion."""

import httpx
import pytest
from pydantic import SecretStr

from webpilot.config import ModelConfig
from webpilot.web.health import inspect_models, model_status


@pytest.mark.parametrize(
    ("code", "payload", "has_key", "status"),
    [
        (200, {"data": [{"id": "other"}, {"id": "test"}]}, True, "online"),
        (200, {"data": [{"id": "test-2"}]}, False, "mismatch"),
        (200, {"data": []}, False, "mismatch"),
        (200, {"object": "test"}, False, "invalid"),
        (200, "not json", False, "invalid"),
        (401, {}, False, "unauthorized"),
        (403, {}, True, "configured"),
        (404, {}, False, "configured"),
        (503, {}, False, "loading"),
        (500, {}, False, "offline"),
        (307, {}, True, "offline"),
    ],
)
async def test_model_discovery_reports_states_and_never_follows_redirects(
    code, payload, has_key, status
):
    seen = []

    def handle(request):
        seen.append(request)
        if isinstance(payload, str):
            return httpx.Response(code, text=payload)
        return httpx.Response(code, json=payload, headers={"Location": "https://example.invalid/"})

    async with httpx.AsyncClient(
        base_url="http://localhost:8181/api/v1/",
        transport=httpx.MockTransport(handle),
        follow_redirects=True,
    ) as client:
        assert await inspect_models(client, "test", has_key=has_key) == status
    assert len(seen) == 1 and seen[0].method == "GET"
    assert str(seen[0].url) == "http://localhost:8181/api/v1/models"
    assert "authorization" not in seen[0].headers


async def test_local_status_and_remote_no_op(monkeypatch):
    seen = []

    async def count(self, request, **kwargs):
        seen.append(request)
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx.AsyncClient, "send", count)
    secret = SecretStr("mock-never-disclose")
    assert (
        await model_status(ModelConfig(base_url="https://example.invalid/v1", api_key=secret))
        == "configured"
    )
    assert not seen
    assert await model_status(ModelConfig(api_key=secret)) == "offline"
    assert len(seen) == 1
    assert "authorization" not in seen[0].headers
    assert "mock-never-disclose" not in str(seen[0].url)
