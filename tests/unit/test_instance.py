"""A second dashboard launcher may only display the already-running local project."""

from unittest.mock import Mock

import httpx
import pytest

from webpilot.web import instance, launcher


async def test_no_marker_means_no_http_request(tmp_path, monkeypatch):
    probe = Mock(side_effect=AssertionError("unrelated server must not be contacted"))
    monkeypatch.setattr(httpx, "AsyncClient", probe)
    with instance.registered(tmp_path / "missing", 8765) as label:
        assert label is None
    with instance.registered(tmp_path, None) as label:
        assert label is None
    with instance.registered(tmp_path, 8764):
        assert not await instance.same_dashboard(tmp_path, 8765)
    assert not await instance.same_dashboard(tmp_path, 8764)
    probe.assert_not_called()


@pytest.mark.parametrize(
    "kind", ["ok", "redirect", "stale", "empty", "malformed", "error", "timeout"]
)
async def test_rechecking_a_live_marker_never_discloses_it(tmp_path, monkeypatch, kind):
    seen = []

    def handle(request):
        seen.append(request.url)
        assert str(request.url) == "http://127.0.0.1:8765/api/health"
        assert request.method == "GET" and not request.content
        assert label not in str(request.headers)
        assert "authorization" not in request.headers
        if kind == "timeout":
            raise httpx.ConnectTimeout("stale marker")
        headers = {instance.HEADER: label}
        code = 200
        if kind == "redirect":
            code = 302
            headers["Location"] = "https://example.org/new"
        elif kind == "stale":
            headers[instance.HEADER] = "0" * 32
        elif kind == "empty":
            headers.clear()
        elif kind == "malformed":
            headers[instance.HEADER] = "../" + label
        elif kind == "error":
            code = 503
        return httpx.Response(code, headers=headers)

    real = httpx.AsyncClient

    def client(**options):
        assert options["trust_env"] is False
        assert options["follow_redirects"] is False
        return real(transport=httpx.MockTransport(handle), **options)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    with instance.registered(tmp_path, 8765) as label:
        assert label
        assert await instance.same_dashboard(tmp_path, 8765) == (kind == "ok")
    assert len(seen) == 1 and not list(tmp_path.iterdir())


async def test_missing_default_browser_leaves_a_copyable_address(monkeypatch, capsys):
    monkeypatch.setattr(launcher.webbrowser, "open", lambda *_, **__: False)
    url = "http://127.0.0.1:8765/"
    await launcher._open(url)
    assert f"手动访问 {url}" in capsys.readouterr().out
