from unittest.mock import MagicMock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from health.router import (
    check_opensandbox_server_health,
    check_postgresql_health,
    check_redis_health,
    get_health_router,
)


def _make_mock_state(db_ok=True, redis_enabled=True, redis_ok=True, backend_ok=True):
    state = MagicMock()
    state.use_redis = redis_enabled
    state.backend.name = "opensandbox"

    if db_ok:
        cursor = MagicMock()
        conn = MagicMock()
        conn.cursor.return_value = cursor
        state.get_db_conn.return_value = conn
    else:
        state.get_db_conn.side_effect = RuntimeError("connection refused")

    if redis_ok:
        state.redis_client.ping.return_value = True
    else:
        state.redis_client.ping.return_value = False

    if backend_ok:
        state.backend.health_check.return_value = True
    else:
        state.backend.health_check.return_value = False

    return state


def _make_app(state, allow_auth=True):
    app = FastAPI()

    def validate_token():
        if not allow_auth:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return {"sub": "user-123"}

    app.include_router(get_health_router(state, validate_token))
    return TestClient(app)


def test_check_postgresql_health_success_and_failure():
    ok_state = _make_mock_state(db_ok=True)
    healthy, msg = check_postgresql_health(ok_state)
    assert healthy is True
    assert "Connected" in msg

    bad_state = _make_mock_state(db_ok=False)
    healthy, msg = check_postgresql_health(bad_state)
    assert healthy is False
    assert "connection refused" in msg


def test_check_redis_health_states():
    disabled_state = _make_mock_state(redis_enabled=False)
    assert check_redis_health(disabled_state) == (True, "Disabled")

    ok_state = _make_mock_state(redis_enabled=True, redis_ok=True)
    assert check_redis_health(ok_state) == (True, "Redis Connected")

    fail_state = _make_mock_state(redis_enabled=True, redis_ok=False)
    assert check_redis_health(fail_state) == (False, "Redis client connection failed")

    exc_state = _make_mock_state(redis_enabled=True)
    exc_state.redis_client.ping.side_effect = ConnectionError("timeout")
    healthy, msg = check_redis_health(exc_state)
    assert healthy is False
    assert "timeout" in msg


def test_check_opensandbox_server_health_states():
    ok_state = _make_mock_state(backend_ok=True)
    healthy, msg = check_opensandbox_server_health(ok_state)
    assert healthy is True
    assert "opensandbox" in msg

    down_state = _make_mock_state(backend_ok=False)
    healthy, msg = check_opensandbox_server_health(down_state)
    assert healthy is False
    assert "unresponsive" in msg

    err_state = _make_mock_state()
    err_state.backend.health_check.side_effect = RuntimeError("upstream down")
    healthy, msg = check_opensandbox_server_health(err_state)
    assert healthy is False
    assert "upstream down" in msg


def test_health_endpoint_all_healthy():
    client = _make_app(_make_mock_state())
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["healthy"] is True
    assert body["status"] == "healthy"
    assert body["dependencies"]["database"]["status"] == "healthy"
    assert body["dependencies"]["cache"]["status"] == "healthy"
    assert body["dependencies"]["opensandbox"]["status"] == "healthy"


def test_health_endpoint_degraded_returns_500():
    client = _make_app(_make_mock_state(db_ok=False))
    res = client.get("/health")
    assert res.status_code == 500
    body = res.json()
    assert body["healthy"] is False
    assert body["status"] == "unhealthy"
    assert body["dependencies"]["database"]["status"] == "unhealthy"


def test_health_endpoint_redis_disabled_still_healthy():
    client = _make_app(_make_mock_state(redis_enabled=False, redis_ok=False))
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["healthy"] is True
    assert body["dependencies"]["cache"]["details"] == "Disabled"


def test_individual_health_endpoints_require_auth_and_report_status():
    unauth_client = _make_app(_make_mock_state(), allow_auth=False)
    assert unauth_client.get("/v1/health").status_code == 401
    assert unauth_client.get("/api/v1/01sbx/postgresql/health").status_code == 401
    assert unauth_client.get("/api/v1/01sbx/redis/health").status_code == 401
    assert unauth_client.get("/api/v1/01sbx/01sandbox/health").status_code == 401

    auth_client = _make_app(_make_mock_state(backend_ok=False), allow_auth=True)
    assert auth_client.get("/api/v1/01sbx/postgresql/health").status_code == 200
    assert auth_client.get("/api/v1/01sbx/redis/health").status_code == 200
    assert auth_client.get("/api/v1/01sbx/01sandbox/health").status_code == 500
