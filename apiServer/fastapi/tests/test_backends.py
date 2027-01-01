from unittest.mock import MagicMock, patch

import httpx
import pytest
from backends import GenericHTTPBackend
from fastapi import HTTPException


def test_generic_http_backend_run_success_and_error():
    backend = GenericHTTPBackend("opensandbox", "http://sandbox:8080")

    ok_resp = MagicMock()
    ok_resp.json.return_value = {
        "stdout": "ok\n",
        "stderr": "",
        "exit_code": 0,
        "sandbox_id": "s1",
    }
    ok_resp.raise_for_status.return_value = None

    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.return_value = ok_resp

    with patch("backends.httpx.Client", return_value=mock_client):
        res = backend.run("print(1)", "python", 10)
    assert res.exit_code == 0
    assert res.stdout == "ok\n"
    assert res.backend == "opensandbox"

    mock_client.__enter__.return_value.post.side_effect = httpx.ReadTimeout("timed out")
    with patch("backends.httpx.Client", return_value=mock_client):
        err_res = backend.run("print(1)", "python", 10)
    assert err_res.exit_code == 1
    assert "timed out" in err_res.stderr


def test_generic_http_backend_health_check():
    backend = GenericHTTPBackend("opensandbox", "http://sandbox:8080")
    mock_client = MagicMock()

    mock_client.__enter__.return_value.get.return_value = MagicMock(status_code=200)
    with patch("backends.httpx.Client", return_value=mock_client):
        assert backend.health_check() is True

    mock_client.__enter__.return_value.get.return_value = MagicMock(status_code=503)
    with patch("backends.httpx.Client", return_value=mock_client):
        assert backend.health_check() is False

    mock_client.__enter__.return_value.get.side_effect = RuntimeError("down")
    with patch("backends.httpx.Client", return_value=mock_client):
        assert backend.health_check() is False


def test_generic_http_backend_get_scan_report_and_delete():
    backend = GenericHTTPBackend("opensandbox", "http://sandbox:8080")
    mock_client = MagicMock()

    mock_client.__enter__.return_value.get.return_value = MagicMock(
        status_code=200, json=lambda: {"summary": {"total": 2}}
    )
    with patch("backends.httpx.Client", return_value=mock_client):
        assert backend.get_scan_report("job-1") == {"summary": {"total": 2}}

    mock_client.__enter__.return_value.get.return_value = MagicMock(status_code=404)
    with patch("backends.httpx.Client", return_value=mock_client):
        with pytest.raises(HTTPException) as exc:
            backend.get_scan_report("job-missing")
        assert exc.value.status_code == 404

    mock_client.__enter__.return_value.delete.return_value = MagicMock(status_code=404)
    with patch("backends.httpx.Client", return_value=mock_client):
        backend.delete_scan_job("job-missing", terminate=True)
        mock_client.__enter__.return_value.delete.assert_called_once()


def test_generic_http_backend_list_sandboxes_handles_list_and_items():
    backend = GenericHTTPBackend("opensandbox", "http://sandbox:8080")
    mock_client = MagicMock()

    mock_client.__enter__.return_value.get.return_value = MagicMock(
        json=lambda: {"items": [{"id": "s1", "status": "running"}]}
    )
    with patch("backends.httpx.Client", return_value=mock_client):
        res = backend.list_sandboxes("owner-tag")
    get = mock_client.__enter__.return_value.get
    assert get.call_args.kwargs["params"]["metadata"] == "sandbox-owner=owner-tag"
    assert len(res) == 1
    assert res[0].id == "s1"
