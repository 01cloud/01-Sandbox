"""Jobs are visible only to their owner, on every route that exposes them."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from auth import validate_token
from core import state
from core.jobs import ownership
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app

BASE = "/api/v1/01sbx"
READ_ROUTES = [
    "/v1/scan-jobs/{id}/report",
    "/v1/scan-status/{id}",
    "/v1/jobs/{id}/events",
    "/v1/jobs/{id}/status",
    "/v1/jobs/{id}/result",
    "/v1/repo-scan/{id}/status",
    "/v1/repo-scan/{id}/result",
    BASE + "/v1/jobs/{id}/status",
    BASE + "/v1/jobs/{id}/result",
    BASE + "/scan-jobs/{id}/report",
    BASE + "/scan-status/{id}",
    BASE + "/scan-jobs/{id}/workspace/main.py",
    BASE + "/scan-jobs%2F{id}/report",
    BASE + "/scan-jobs//{id}/report",
]
DELETE_ROUTES = [
    "/v1/jobs/{id}?purge=true",
    BASE + "/v1/jobs/{id}?purge=true",
    BASE + "/scan-jobs/{id}",
]


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def jobs():
    with patch.object(state, "use_redis", False), patch.object(
        state, "backend", MagicMock()
    ) as backend:
        backend.get_scan_report.return_value = {"findings": []}
        backend.get_scan_status.return_value = {"status": "Running"}
        for job_id, user in (("job-a", "alice"), ("job-b", "bob")):
            for kind in ("quick-scan", "repo-scan"):
                state.job_tracker.create_job(
                    f"{job_id}-{kind}", kind, {"user_id": user}
                )
        yield backend
        state.job_tracker._jobs.clear()
        state.latest_job_ids.clear()
        ownership._expected_reports.clear()


@pytest.fixture
def upstream():
    """Captures requests the proxy sends upstream."""
    http = MagicMock()
    http.__aenter__ = AsyncMock(return_value=http)
    http.__aexit__ = AsyncMock(return_value=False)
    http.request = AsyncMock(
        return_value=MagicMock(status_code=200, content=b'{"ok": true}', headers={})
    )
    with patch("proxy.router.httpx.AsyncClient", return_value=http):
        yield http.request


def login(user):
    app.dependency_overrides[validate_token] = lambda: {"sub": user}


@pytest.mark.parametrize("route", READ_ROUTES)
def test_reads_need_login_and_ownership(client, jobs, upstream, route):
    url = route.format(id="job-a-quick-scan")
    assert client.get(url).status_code == 401
    login("bob")
    assert client.get(url).status_code == 403
    assert client.get(route.format(id="unknown")).status_code == 404
    upstream.assert_not_called()
    jobs.get_scan_report.assert_not_called()


@pytest.mark.parametrize("route", DELETE_ROUTES)
def test_deletes_need_ownership(client, jobs, upstream, route):
    login("bob")
    with patch("core.queue.is_available", return_value=True), patch(
        "core.queue.publish", new_callable=AsyncMock
    ) as publish:
        res = client.delete(route.format(id="job-a-quick-scan"))
    assert res.status_code == 403
    publish.assert_not_called()
    upstream.assert_not_called()
    assert state.job_tracker.get_job("job-a-quick-scan")


def test_owner_can_read_reports(client, jobs, upstream):
    login("alice")
    assert client.get("/v1/scan-jobs/job-a-quick-scan/report").status_code == 200
    assert client.get("/v1/jobs/job-a-quick-scan/result").status_code == 200
    # The path polled by the dashboard's bulk scan
    res = client.get(f"{BASE}/scan-jobs/job-a-quick-scan/report")
    assert res.status_code == 200
    assert upstream.call_args.kwargs["url"].endswith(
        f"{BASE}/scan-jobs/job-a-quick-scan/report"
    )


@pytest.mark.parametrize(
    "url,kind",
    [
        ("/v1/jobs?job_type=quick-scan", "quick-scan"),
        (f"{BASE}/jobs?job_type=quick-scan", "quick-scan"),
        ("/v1/repo-scan/jobs", "repo-scan"),
    ],
)
def test_lists_show_only_own_jobs(client, jobs, url, kind):
    login("bob")
    res = client.get(url)
    assert res.status_code == 200
    assert [j["job_id"] for j in res.json()] == [f"job-b-{kind}"]


def test_latest_job_is_per_user(client, jobs):
    state.latest_job_ids["alice"] = "job-a-quick-scan"
    login("alice")
    assert client.get("/v1/job-id").json() == {"job_id": "job-a-quick-scan"}
    login("bob")
    assert client.get("/v1/job-id").status_code == 404
    assert client.get("/v1/job-status").status_code == 404


@pytest.mark.parametrize("path", ["job_id", "job_status", "scan-status"])
def test_proxy_hides_global_latest_job(client, jobs, upstream, path):
    login("bob")
    assert client.get(f"{BASE}/{path}").status_code == 404
    upstream.assert_not_called()


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", f"{BASE}/sandboxes/x/report"),
        ("DELETE", f"{BASE}/sandboxes/health"),
        ("POST", f"{BASE}/sandboxes/x/docs"),
        ("GET", f"{BASE}/sandboxes/x/proxy/80/health"),
    ],
)
def test_public_suffix_does_not_bypass_login(client, jobs, upstream, method, path):
    assert client.request(method, path).status_code == 401
    upstream.assert_not_called()


def test_proxy_rejects_path_traversal(jobs):
    for path in (
        f"{BASE}/scan-jobs/job-b-quick-scan/../job-a-quick-scan/report",
        f"{BASE}/scan-jobs/job-b-quick-scan/%2e%2e/job-a-quick-scan/report",
    ):
        with pytest.raises(HTTPException) as exc:
            ownership.authorize_proxy_request(state, "GET", path, {"sub": "bob"})
        assert exc.value.status_code == 400


def test_sandbox_app_paths_are_not_mistaken_for_jobs(jobs):
    ownership.authorize_proxy_request(
        state, "GET", f"{BASE}/sandboxes/x/proxy/80/jobs/1", {"sub": "bob"}
    )


def test_sandbox_can_upload_expected_report_once(client, jobs, upstream):
    url = f"{BASE}/scan-jobs/child-1/report"
    assert client.post(url, json={"findings": []}).status_code == 401
    upstream.assert_not_called()

    ownership.expect_report_upload(state, "child-1")
    assert client.post(url, json={"findings": []}).status_code == 200
    assert upstream.call_args.kwargs["url"].endswith(url)
    assert client.post(url, json={"findings": []}).status_code == 401


def test_report_upload_window_uses_redis(jobs):
    redis = MagicMock()
    redis.get.side_effect = lambda k: "1" if k == "job:j:awaiting_report" else None
    with patch.object(state, "use_redis", True), patch.object(
        state, "redis_client", redis
    ):
        ownership.expect_report_upload(state, "j")
        redis.set.assert_called_once_with("job:j:awaiting_report", "1", ex=3600)
        assert ownership.is_report_upload_expected(state, "j")
        assert not ownership.is_report_upload_expected(state, "other")


def test_ownership_from_redis_when_job_is_on_another_pod(jobs):
    redis = MagicMock()
    redis.get.return_value = json.dumps({"user_id": "alice"}).encode()
    with patch.object(state, "use_redis", True), patch.object(
        state, "redis_client", redis
    ):
        ownership.require_job_owner(state, "remote", {"sub": "alice"})
        with pytest.raises(HTTPException) as exc:
            ownership.require_job_owner(state, "remote", {"sub": "bob"})
    assert exc.value.status_code == 403
