"""
Per-job tokens that let a scan pod upload its own logs and report.

Scan pods run untrusted code, so they must never hold the server API key. They
get a signature of their job ID instead, which is useless for any other job.
"""

import hashlib
import hmac
from typing import Optional

from src.config import get_config

UPLOAD_TOKEN_HEADER = "X-Upload-Token"


def create_upload_token(job_id: str) -> Optional[str]:
    """Return the token for a job, or None when the server has no API key."""
    api_key = (get_config().server.api_key or "").strip()
    if not api_key:
        return None
    message = f"scan-upload:{job_id}".encode()
    return hmac.new(api_key.encode(), message, hashlib.sha256).hexdigest()


def is_valid_upload_token(job_id: str, token: Optional[str]) -> bool:
    expected = create_upload_token(job_id)
    if not expected or not token:
        return False
    return hmac.compare_digest(expected.encode(), token.encode())
