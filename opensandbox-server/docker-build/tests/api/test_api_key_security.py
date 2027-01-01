"""API key enforcement, scan pod uploads, header stripping and host mounts."""

import os
import re
import sys
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)

from src import config
from src.api.lifecycle import SENSITIVE_HEADERS, router
from src.api.schema import Host, ImageSpec, Volume
from src.config import ServerConfig, StorageConfig
from src.middleware.auth import AuthMiddleware
from src.services.k8s.ocm_provider import OcmWorkloadProvider
from src.services.upload_token import create_upload_token
from src.services.validators import ensure_volumes_valid

BASE = "/api/v1/01sbx"
KEY = "test-server-key"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("SCAN_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(config.get_config().server, "api_key", KEY)
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.include_router(router, prefix=BASE)
    return TestClient(app)


def test_api_key_is_read_from_environment(monkeypatch):
    monkeypatch.setenv("OPENSANDBOX_API_KEY", "from-env")
    assert ServerConfig().api_key == "from-env"
    assert ServerConfig(api_key="explicit").api_key == "explicit"


def test_requests_need_the_api_key(client):
    url = f"{BASE}/scan-jobs/job-1/report"
    assert client.get(url).status_code == 401
    assert client.get(f"{BASE}/sandboxes").status_code == 401
    headers = {"OPEN-SANDBOX-API-KEY": KEY}
    assert client.get(url, headers=headers).status_code == 404


def test_upload_token_works_only_for_its_own_job(client):
    headers = {"X-Upload-Token": create_upload_token("job-1")}
    report = {"findings": []}

    def post(path, **kwargs):
        return client.post(f"{BASE}/{path}", headers=headers, **kwargs).status_code

    assert post("scan-jobs/job-1/report", json=report) == 200
    assert post("scan-jobs/job-1/logs", content="line") == 200
    assert post("scan-jobs/job-2/report", json=report) == 401
    assert post("sandboxes", json={}) == 401
    # Uploading must not grant reading
    url = f"{BASE}/scan-jobs/job-1/report"
    assert client.get(url, headers=headers).status_code == 401
    assert client.post(url, json=report).status_code == 401


def test_scan_pod_gets_its_token_but_never_the_key(client):
    provider = OcmWorkloadProvider(k8s_client=MagicMock())
    provider.create_workload(
        sandbox_id="sandbox-1",
        namespace="ns",
        image_spec=ImageSpec(uri="scanner"),
        entrypoint=["run"],
        env={},
        resource_limits={},
        labels={},
        expires_at=None,
        execd_image="execd",
        extensions={"job_id": "job-1", "target_cluster": "spoke"},
    )
    sent = str(provider.k8s_client.mock_calls)
    tokens = set(re.findall(r"X-Upload-Token: (\w+)", sent))
    assert tokens == {create_upload_token("job-1")}
    assert KEY not in sent


def test_api_key_is_not_forwarded_into_sandboxes():
    assert AuthMiddleware.API_KEY_HEADER.lower() in SENSITIVE_HEADERS


def test_empty_allowlist_blocks_all_host_mounts():
    volume = Volume(name="v", host=Host(path="/data/x"), mountPath="/mnt")
    with pytest.raises(HTTPException) as exc:
        ensure_volumes_valid([volume], StorageConfig().allowed_host_paths)
    assert exc.value.status_code == 400
    ensure_volumes_valid([volume], ["/data"])
