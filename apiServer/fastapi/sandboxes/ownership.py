"""Sandbox access control.

Each sandbox carries its owner in its metadata, which the runtime stores as a
label for as long as the sandbox exists.
"""

from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import parse_qsl, urlencode

import httpx
from config import opensandbox_headers
from fastapi import HTTPException

OWNER_KEY = "sandbox-owner"
_SANDBOX_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def owner_tag(user_data: dict) -> str:
    """Label-safe owner value. User IDs contain characters labels don't allow."""
    user_id = user_data.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    return hashlib.sha256(user_id.encode()).hexdigest()[:40]


def owner_filter(owner: str, existing: str = "") -> str:
    """Metadata query that limits a sandbox listing to one owner."""
    try:
        filters = dict(parse_qsl(existing, keep_blank_values=True, strict_parsing=True))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid metadata filter")
    return urlencode({**filters, OWNER_KEY: owner})


def drop_internal_extensions(extensions: dict | None) -> dict | None:
    """Remove the job ID, which gives a sandbox the right to upload that job's report."""
    if not isinstance(extensions, dict):
        return None
    return {k: v for k, v in extensions.items() if k != "job_id"}


def owned_create_body(body: bytes, owner: str) -> bytes:
    """Stamp the owner on a sandbox creation request and refuse storage mounts."""
    try:
        payload = json.loads(body)
        metadata = payload.get("metadata") or {}
        payload["metadata"] = {**metadata, OWNER_KEY: owner}
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid sandbox request")
    # A volume can name any host path, or the claim holding every user's scans.
    if payload.get("volumes"):
        raise HTTPException(status_code=403, detail="Volumes are not allowed")
    payload["extensions"] = drop_internal_extensions(payload.get("extensions"))
    return json.dumps(payload).encode()


async def require_sandbox_owner(
    collection_url: str, sandbox_id: str, owner: str
) -> None:
    """Raise 404 unless the sandbox exists and belongs to this owner."""
    not_found = HTTPException(status_code=404, detail="Sandbox not found")
    if not _SANDBOX_ID.fullmatch(sandbox_id):
        raise not_found
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.get(
                f"{collection_url}/{sandbox_id}", headers=opensandbox_headers()
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Sandbox service unavailable")
    if res.status_code == 404:
        raise not_found
    if res.status_code != 200:
        raise HTTPException(status_code=502, detail="Sandbox service unavailable")
    if (res.json().get("metadata") or {}).get(OWNER_KEY) != owner:
        raise not_found
