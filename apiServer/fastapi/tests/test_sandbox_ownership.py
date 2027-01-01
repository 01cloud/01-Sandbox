"""Sandboxes are visible to and controlled by their owner only."""

import json
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs

import httpx
import pytest
from auth import validate_token
from core import state
from core.jobs.ownership import authorize_proxy_request
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app
from sandboxes.models import ScanJobRequest
from sandboxes.ownership import OWNER_KEY, owner_tag

BASE = "/api/v1/01sbx"
ALICE, BOB = {"sub": "auth0|alice"}, {"sub": "auth0|bob"}
SANDBOXES = {
    "sbx-alice": {OWNER_KEY: owner_tag(ALICE)},
    "sbx-bob": {OWNER_KEY: owner_tag(BOB)},
    "sbx-untagged": None,
}
ACTIONS = [
    ("GET", ""),
    ("DELETE", ""),
    ("POST", "/pause"),
    ("POST", "/resume"),
    ("POST", "/renew-expiration"),
    ("GET", "/endpoints/8080"),
    ("GET", "/proxy/8080/index.html"),
    ("POST", "/proxy/8080/jobs/1"),
]


@pytest.fixture
def upstream():
    """Fake OpenSandbox server that records what the proxy forwards."""
    http = MagicMock()
    http.__aenter__ = AsyncMock(return_value=http)
    http.__aexit__ = AsyncMock(return_value=False)

    async def lookup(url, **_):
        sandbox_id = url.rsplit("/", 1)[1]
        assert url.endswith(f"{BASE}/sandboxes/{sandbox_id}")
        if sandbox_id not in SANDBOXES:
            return httpx.Response(404, json={})
        return httpx.Response(200, json={"metadata": SANDBOXES[sandbox_id]})

    http.get = lookup
    http.request = AsyncMock(return_value=httpx.Response(200, json={"ok": True}))
    with patch("httpx.AsyncClient", return_value=http):
        yield http.request


@pytest.fixture
def client():
    app.dependency_overrides[validate_token] = lambda: BOB
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.mark.parametrize("method,suffix", ACTIONS)
@pytest.mark.parametrize("sandbox_id", ["sbx-alice", "sbx-untagged", "sbx-none"])
def test_cannot_touch_sandboxes_of_others(client, upstream, method, suffix, sandbox_id):
    res = client.request(method, f"{BASE}/sandboxes/{sandbox_id}{suffix}")
    assert res.status_code == 404
    upstream.assert_not_called()


@pytest.mark.parametrize("method,suffix", ACTIONS)
def test_owner_can_control_sandbox(client, upstream, method, suffix):
    res = client.request(method, f"{BASE}/sandboxes/sbx-bob{suffix}")
    assert res.status_code == 200
    assert upstream.call_args.kwargs["url"].endswith(f"/sandboxes/sbx-bob{suffix}")


def test_list_is_filtered_and_filter_cannot_be_overridden(client, upstream):
    query = f"metadata=team%3Dx%26{OWNER_KEY}%3D{owner_tag(ALICE)}&page=2"
    assert client.get(f"{BASE}/sandboxes?{query}").status_code == 200
    params = upstream.call_args.kwargs["params"]
    assert params["page"] == "2"
    assert parse_qs(params["metadata"]) == {
        "team": ["x"],
        OWNER_KEY: [owner_tag(BOB)],
    }


def test_create_is_stamped_with_real_owner(client, upstream):
    body = {"image": {"uri": "x"}, "metadata": {"a": "b", OWNER_KEY: "forged"}}
    assert client.post(f"{BASE}/sandboxes", json=body).status_code == 200
    sent = json.loads(upstream.call_args.kwargs["content"])
    assert sent["metadata"] == {"a": "b", OWNER_KEY: owner_tag(BOB)}


@pytest.mark.parametrize(
    "volume",
    [
        {"name": "v", "host": {"path": "/"}, "mountPath": "/m"},
        {"name": "v", "pvc": {"claimName": "scan-pvc"}, "mountPath": "/m"},
    ],
)
def test_create_cannot_mount_storage(client, upstream, volume):
    res = client.post(f"{BASE}/sandboxes", json={"volumes": [volume]})
    assert res.status_code == 403
    upstream.assert_not_called()


@pytest.mark.parametrize("body", [b"[]", b"not json", b'{"metadata": "x"}'])
def test_create_rejects_malformed_body(client, upstream, body):
    assert client.post(f"{BASE}/sandboxes", content=body).status_code == 400
    upstream.assert_not_called()


@pytest.mark.parametrize(
    "path", ["sandboxes%3Fx=1", "sandboxes%23", "scan-status%3Fx=1"]
)
def test_encoded_delimiters_cannot_skip_checks(client, upstream, path):
    assert client.get(f"{BASE}/{path}").status_code in (400, 404)
    upstream.assert_not_called()


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "sandboxes%3Fx=1"),
        ("GET", "sandboxes/sbx-bob/%2e%2e/sbx-alice"),
        ("GET", "scan%2Dstatus"),
        ("POST", "scan%2Djobs"),
    ],
)
def test_double_encoded_paths_cannot_skip_checks(method, path):
    # The path as routing sees it: decoded once, still encoded for upstream.
    with pytest.raises(HTTPException) as exc:
        authorize_proxy_request(state, method, f"{BASE}/{path}", BOB)
    assert exc.value.status_code in (400, 404)


def test_double_encoded_sandbox_path_is_recognised():
    segments = authorize_proxy_request(
        state, "GET", f"{BASE}/%73andboxes/sbx-alice", BOB
    )
    assert segments[-2:] == ["sandboxes", "sbx-alice"]


def test_direct_routes_use_owner(client):
    backend = MagicMock()
    backend.list_sandboxes.return_value = []
    backend.create_sandbox.return_value = {"id": "s"}
    with patch.object(state, "backend", backend):
        assert client.get("/v1/sandboxes").status_code == 200
        res = client.post("/v1/sandboxes", json={"image": {"uri": "x"}})
    assert res.status_code == 200
    backend.list_sandboxes.assert_called_once_with(owner_tag(BOB))
    req = backend.create_sandbox.call_args.args[0]
    assert req.metadata == {OWNER_KEY: owner_tag(BOB)}


def test_scan_submission_cannot_choose_image_or_folder():
    req = ScanJobRequest(
        metadata={
            "image": "evil",
            "sandboxImage": "evil",
            "parent_job_id": "../victim",
            "runtime": "gvisor",
        }
    )
    assert req.metadata == {"runtime": "gvisor"}


def test_create_cannot_claim_another_job(client, upstream):
    extensions = {"job_id": "victim-job", "secure_runtime": "gvisor"}
    body = {"image": {"uri": "x"}, "extensions": extensions}
    assert client.post(f"{BASE}/sandboxes", json=body).status_code == 200
    sent = json.loads(upstream.call_args.kwargs["content"])
    assert sent["extensions"] == {"secure_runtime": "gvisor"}
