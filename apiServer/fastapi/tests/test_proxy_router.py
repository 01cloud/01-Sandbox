from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from proxy.router import get_proxy_router


def _make_client(allow_auth=True):
    state = MagicMock()

    def validate_token():
        if not allow_auth:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return {"sub": "user-123"}

    app = FastAPI()
    app.include_router(get_proxy_router(state, validate_token))
    return TestClient(app)


def test_proxy_docs_requires_auth_and_renders_swagger():
    unauth = _make_client(allow_auth=False)
    assert unauth.get("/api/01sbx/docs").status_code == 401

    auth = _make_client(allow_auth=True)
    res = auth.get("/api/01sbx/docs")
    assert res.status_code == 200
    assert "01SBX" in res.text


def test_proxy_openapi_spec_patches_servers_and_security():
    client = _make_client(allow_auth=True)

    upstream_resp = MagicMock()
    upstream_resp.status_code = 200
    upstream_resp.json.return_value = {"openapi": "3.1.0", "paths": {}}

    mock_async_client = MagicMock()
    mock_async_client.__aenter__ = AsyncMock(return_value=mock_async_client)
    mock_async_client.__aexit__ = AsyncMock(return_value=False)
    mock_async_client.get = AsyncMock(return_value=upstream_resp)

    with patch(
        "proxy.router.opensandbox_base_url", return_value="http://upstream:8080"
    ):
        with patch("proxy.router.httpx.AsyncClient", return_value=mock_async_client):
            res = client.get("/api/01sbx/openapi.json")

    assert res.status_code == 200
    body = res.json()
    assert body["servers"] == [{"url": "/api/01sbx"}]
    assert "BearerAuth" in body["components"]["securitySchemes"]


def test_proxy_openapi_spec_returns_404_when_upstream_missing():
    client = _make_client(allow_auth=True)

    upstream_resp = MagicMock(status_code=404)
    mock_async_client = MagicMock()
    mock_async_client.__aenter__ = AsyncMock(return_value=mock_async_client)
    mock_async_client.__aexit__ = AsyncMock(return_value=False)
    mock_async_client.get = AsyncMock(return_value=upstream_resp)

    with patch(
        "proxy.router.opensandbox_base_url", return_value="http://upstream:8080"
    ):
        with patch("proxy.router.httpx.AsyncClient", return_value=mock_async_client):
            res = client.get("/api/01sbx/openapi.json")

    assert res.status_code == 404
