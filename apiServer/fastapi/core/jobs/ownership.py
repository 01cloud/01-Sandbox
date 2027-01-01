"""Job access control shared by every route that reads or changes a scan job."""

from __future__ import annotations

import json
import re
import time
from urllib.parse import unquote

from fastapi import HTTPException

# Longer than the 15 minute sandbox lifetime, to allow for slow provisioning.
REPORT_UPLOAD_WINDOW_SECONDS = 3600

_expected_reports: dict[str, float] = {}

_JOB_ROUTES = {"scan-jobs", "scan-status", "jobs"}
# Upstream routes that answer for "the latest job", whoever submitted it.
_LATEST_JOB_ROUTES = {"job_id", "job_status"}
_PUBLIC_PROXY_ROUTES = {"docs", "redoc", "openapi.json", "health"}


def require_job_owner(state, job_id: str, user_data: dict) -> None:
    """
    Raise unless the caller owns the job.

    A job with no ownership record is treated as not found, because nothing
    proves who it belongs to.
    """
    job = state.job_tracker.get_job(job_id)
    metadata = job.metadata if job else None

    if metadata is None and state.use_redis and state.redis_client:
        raw = state.redis_client.get(f"job:{job_id}:metadata")
        if raw:
            try:
                metadata = json.loads(raw)
            except ValueError:
                metadata = None

    if not metadata:
        raise HTTPException(status_code=404, detail="Job not found")

    user_id = user_data.get("sub")
    if not user_id or metadata.get("user_id") != user_id:
        raise HTTPException(
            status_code=403, detail="Forbidden: You do not own this job."
        )


def authorize_proxy_request(
    state, method: str, path: str, user_data: dict
) -> list[str]:
    """
    Apply login and job ownership rules to a path about to be sent upstream.

    Returns the decoded path segments.
    """
    # Decode fully, so an encoded path can't mean something else upstream.
    decoded = path
    while (once := unquote(decoded)) != decoded:
        decoded = once
    segments = [s for s in decoded.split("/") if s]
    # "?" and "#" would end the path early once it is placed in the upstream URL.
    if any(s in (".", "..") for s in segments) or re.search(r"[?#\\]", decoded):
        raise HTTPException(status_code=400, detail="Invalid path")

    if not user_data.get("sub"):
        # validate_token lets any path with a public suffix through without a
        # login. Upstream calls carry our credentials, so allow only the real
        # public pages: /api/{backend}/health or /api/{version}/{backend}/health.
        is_public = (
            method == "GET"
            and len(segments) <= 4
            and segments[-1] in _PUBLIC_PROXY_ROUTES
        )
        if not is_public:
            raise HTTPException(status_code=401, detail="Authentication required")

    # Only the leading segments are upstream routes. Deeper ones may belong to an
    # app running inside a sandbox (/sandboxes/{id}/proxy/{port}/jobs/1).
    for index, segment in enumerate(segments[:5]):
        if segment in _LATEST_JOB_ROUTES:
            raise HTTPException(status_code=404, detail="Specify a job ID")
        if segment in _JOB_ROUTES:
            if index + 1 < len(segments):
                require_job_owner(state, segments[index + 1], user_data)
            elif segment != "jobs":
                # Includes submitting a scan, which has its own validated route.
                raise HTTPException(status_code=404, detail="Specify a job ID")
            break
    return segments


def expect_report_upload(state, job_id: str) -> None:
    """Allow the sandbox scanning this job to upload its report once."""
    if state.use_redis and state.redis_client:
        state.redis_client.set(
            f"job:{job_id}:awaiting_report", "1", ex=REPORT_UPLOAD_WINDOW_SECONDS
        )
        return
    now = time.monotonic()
    for expired in [j for j, deadline in _expected_reports.items() if deadline < now]:
        del _expected_reports[expired]
    _expected_reports[job_id] = now + REPORT_UPLOAD_WINDOW_SECONDS


def is_report_upload_expected(state, job_id: str) -> bool:
    if state.use_redis and state.redis_client:
        return bool(state.redis_client.get(f"job:{job_id}:awaiting_report"))
    return _expected_reports.get(job_id, 0) > time.monotonic()


def finish_report_upload(state, job_id: str) -> None:
    if state.use_redis and state.redis_client:
        state.redis_client.delete(f"job:{job_id}:awaiting_report")
    else:
        _expected_reports.pop(job_id, None)
