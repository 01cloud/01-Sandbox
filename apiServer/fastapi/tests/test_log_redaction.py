"""Credentials must never reach the logs."""

import logging

from core.middleware import log_requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from observability.logging import RedactQueryTokens


def test_request_log_has_no_credentials(capsys):
    app = FastAPI()
    app.middleware("http")(log_requests)

    @app.get("/v1/ping")
    def ping():
        return {}

    headers = {"Authorization": "Bearer SECRET", "Cookie": "inspector_auth=SECRET"}
    TestClient(app).get("/v1/ping?token=SECRET", headers=headers)
    out = capsys.readouterr().out
    assert "GET /v1/ping" in out
    assert "SECRET" not in out


def test_access_log_hides_token_query_parameter():
    path = "/v1/jobs/1/status?since=0&token=SECRET&x=1"
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", path, "1.1", 200),
        None,
    )
    assert RedactQueryTokens().filter(record)
    message = record.getMessage()
    assert "SECRET" not in message
    assert "since=0&token=[REDACTED]&x=1" in message
