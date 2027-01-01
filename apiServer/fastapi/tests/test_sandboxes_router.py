from unittest.mock import MagicMock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sandboxes.models import RunResponse, SandboxResponse
from sandboxes.router import get_sandboxes_router


def _make_client(allow_auth=True):
    state = MagicMock()
    state.backend.run.return_value = RunResponse(
        stdout="hello\n",
        stderr="",
        exit_code=0,
        duration_ms=12.5,
        sandbox_id="sbx-1",
        backend="opensandbox",
    )
    state.backend.create_sandbox.return_value = SandboxResponse(
        id="sbx-new-1",
        status="running",
    )
    state.backend.list_sandboxes.return_value = [
        SandboxResponse(id="sbx-1", status="running")
    ]

    def validate_token():
        if not allow_auth:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return {"sub": "user-123"}

    app = FastAPI()
    app.include_router(get_sandboxes_router(state, validate_token))
    return TestClient(app), state


def test_run_code_success():
    client, state = _make_client()
    res = client.post(
        "/run",
        json={"code": "print('hello')", "language": "python", "timeout": 15},
    )
    assert res.status_code == 200
    assert res.json()["stdout"] == "hello\n"
    state.backend.run.assert_called_once_with("print('hello')", "python", 15)


def test_run_code_validation_errors():
    client, _ = _make_client()
    # Unsupported language
    res_lang = client.post("/run", json={"code": "echo 1", "language": "ruby"})
    assert res_lang.status_code == 422

    # Timeout outside [1, 120]
    res_low = client.post(
        "/run", json={"code": "echo 1", "language": "bash", "timeout": 0}
    )
    assert res_low.status_code == 422

    res_high = client.post(
        "/run", json={"code": "echo 1", "language": "bash", "timeout": 121}
    )
    assert res_high.status_code == 422


def test_create_and_list_sandboxes_auth_enforced():
    unauth_client, _ = _make_client(allow_auth=False)
    assert (
        unauth_client.post(
            "/v1/sandboxes", json={"image": {"uri": "python:3.12-slim"}}
        ).status_code
        == 401
    )
    assert unauth_client.get("/v1/sandboxes").status_code == 401


def test_create_and_list_sandboxes_success():
    client, _ = _make_client(allow_auth=True)
    create_res = client.post(
        "/v1/sandboxes",
        json={"image": {"uri": "python:3.12-slim"}, "timeout": 300},
    )
    assert create_res.status_code == 200
    assert create_res.json()["id"] == "sbx-new-1"

    list_res = client.get("/v1/sandboxes")
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1
    assert list_res.json()[0]["id"] == "sbx-1"
