from core.middleware import cookie_auth_redirect_middleware, log_requests
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _make_app():
    app = FastAPI(docs_url=None)
    app.middleware("http")(cookie_auth_redirect_middleware)
    app.middleware("http")(log_requests)

    @app.get("/docs")
    def docs_route():
        return {"page": "docs"}

    @app.get("/api/01sbx/docs")
    def api_docs_route():
        return {"page": "api_docs"}

    @app.get("/v1/ping")
    def ping():
        return {"ok": True}

    return TestClient(app)


def test_middleware_passes_through_docs_and_api_routes():
    client = _make_app()
    assert client.get("/docs").json() == {"page": "docs"}
    assert client.get("/api/01sbx/docs").json() == {"page": "api_docs"}
    assert client.get("/v1/ping", headers={"X-Test": "1"}).json() == {"ok": True}
