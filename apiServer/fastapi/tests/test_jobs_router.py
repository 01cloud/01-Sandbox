import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import core.jobs.router as jobs_router
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _make_event(msg: str, progress: int = 50):
    return SimpleNamespace(
        message=msg,
        progress=progress,
        model_dump_json=lambda: json.dumps({"message": msg, "progress": progress}),
    )


def _make_app(user_sub="user-1"):
    app = FastAPI()
    app.include_router(jobs_router.router)
    app.dependency_overrides[jobs_router.validate_token] = lambda: {"sub": user_sub}
    return TestClient(app)


def test_list_jobs_combines_memory_and_redis_and_cleans_stale():
    mock_state = MagicMock()
    mock_state.use_redis = True

    active_job = SimpleNamespace(
        job_id="job-active",
        job_type="scan",
        step="SCANNING",
        event_log=[_make_event("Scanning files", 60)],
        metadata={"user_id": "user-1", "submitted_at": "2026-12-09T10:00:00Z"},
    )
    stale_job = SimpleNamespace(
        job_id="job-stale",
        job_type="scan",
        step="SCANNING",
        event_log=[_make_event("Finishing", 90)],
        metadata={"user_id": "user-1", "submitted_at": "2026-12-09T09:00:00Z"},
    )
    other_user_job = SimpleNamespace(
        job_id="job-other",
        job_type="scan",
        step="SCANNING",
        event_log=[],
        metadata={"user_id": "user-2", "submitted_at": "2026-12-09T11:00:00Z"},
    )
    mock_state.job_tracker._jobs = {
        "job-active": active_job,
        "job-stale": stale_job,
        "job-other": other_user_job,
    }

    redis_data = {
        "job:job-active:status": b"SCANNING",
        "job:job-stale:status": b"DONE",
        "job:job-hist:status": b"DONE",
        "job:job-hist:metadata": json.dumps(
            {
                "job_type": "scan",
                "user_id": "user-1",
                "submitted_at": "2026-12-09T08:00:00Z",
            }
        ),
    }
    mock_state.redis_client.get.side_effect = lambda k: redis_data.get(k)
    mock_state.redis_client.keys.return_value = [
        "job:job-active:status",
        "job:job-hist:status",
    ]
    mock_state.redis_client.llen.return_value = 3
    mock_state.redis_client.lindex.return_value = json.dumps({"message": "Completed"})

    with patch.object(jobs_router, "state", mock_state):
        client = _make_app("user-1")
        res = client.get("/v1/jobs?job_type=scan")

    assert res.status_code == 200
    data = res.json()
    assert [j["job_id"] for j in data] == ["job-active", "job-hist"]
    assert "job-stale" not in mock_state.job_tracker._jobs


def test_get_job_events_ownership_and_since_offset():
    mock_state = MagicMock()
    mock_state.use_redis = False
    job = SimpleNamespace(
        metadata={"user_id": "user-1"},
        event_log=[_make_event("e0", 10), _make_event("e1", 50)],
    )
    mock_state.job_tracker.get_job.return_value = job

    with patch.object(jobs_router, "state", mock_state):
        res_ok = _make_app("user-1").get("/v1/jobs/j1/events?since=1")
        assert res_ok.status_code == 200
        assert res_ok.json() == [{"message": "e1", "progress": 50}]

        res_forbidden = _make_app("user-2").get("/v1/jobs/j1/events")
        assert res_forbidden.status_code == 403


def test_get_job_result_fallbacks_and_404():
    mock_state = MagicMock()
    mock_state.use_redis = True
    mock_state.job_tracker.get_job.return_value = None
    mock_state.redis_client.get.side_effect = lambda k: (
        json.dumps({"user_id": "user-1"})
        if k == "job:j1:metadata"
        else json.dumps({"findings": []})
        if k == "job:j1:result"
        else None
    )

    with patch.object(jobs_router, "state", mock_state):
        res_redis = _make_app("user-1").get("/v1/jobs/j1/result")
        assert res_redis.status_code == 200
        assert res_redis.json() == {"findings": []}

        res_forbidden = _make_app("user-2").get("/v1/jobs/j1/result")
        assert res_forbidden.status_code == 403

    mock_state.redis_client.get.return_value = None
    mock_state.redis_client.get.side_effect = None
    mock_state.backend.get_scan_report.return_value = None

    with patch.object(jobs_router, "state", mock_state):
        res_missing = _make_app("user-1").get("/v1/jobs/missing/result")
        assert res_missing.status_code == 404
