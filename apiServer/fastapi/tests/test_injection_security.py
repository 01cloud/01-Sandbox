"""Regression tests: unauthenticated execution, forged tokens, git injection, CORS."""

import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from auth import token_validator
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sandboxes.router import get_sandboxes_router
from scan_repository.private_clone import (
    check_repo_access,
    clone_private_repo,
    is_safe_repo_url,
)
from starlette.requests import Request

DOMAIN = "tenant.us.auth0.com"


@pytest.mark.parametrize("cookie", [None, "inspector_auth=x.y.z"])
def test_run_rejects_requests_without_explicit_token(cookie):
    state = MagicMock()
    app = FastAPI()
    app.include_router(get_sandboxes_router(state, token_validator.validate_token))
    res = TestClient(app).post(
        "/run",
        json={"code": "id", "language": "bash"},
        headers={"cookie": cookie} if cookie else {},
    )
    assert res.status_code == 401
    state.backend.run.assert_not_called()


@pytest.mark.parametrize(
    "issuer,trusted",
    [
        (f"https://{DOMAIN}/", True),
        (f"https://{DOMAIN}", True),
        (f"https://{DOMAIN}.evil.com/", False),
        (f"https://evil.com/{DOMAIN}/", False),
        (f"https://{DOMAIN}@evil.com/", False),
        (f"http://{DOMAIN}/", False),
        (None, False),
    ],
)
def test_issuer_must_match_exactly(issuer, trusted):
    assert token_validator.is_trusted_auth0_issuer(issuer, DOMAIN) is trusted


async def test_token_signed_by_attacker_is_rejected():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    attacker_keys = jwt.PyJWKSet.from_dict(
        {"keys": [{**jwk, "kid": "evil", "alg": "RS256", "use": "sig"}]}
    )
    token = jwt.encode(
        {"sub": "victim", "iss": f"https://{DOMAIN}.evil.com/", "aud": "api"},
        key,
        algorithm="RS256",
        headers={"kid": "evil"},
    )
    conf = {
        "auth0_domain": DOMAIN,
        "auth0_audience": "api",
        "algorithm": "RS256",
        "issuer": "01 Sandbox",
        "public_jwks": '{"keys": [%s]}'
        % jwt.algorithms.RSAAlgorithm.to_jwk(
            rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
        ),
    }
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/v1/api-keys",
            "query_string": b"",
            "headers": [(b"authorization", f"Bearer {token}".encode())],
        }
    )
    fetch = AsyncMock(return_value=attacker_keys)
    with patch.object(token_validator, "jwt_config", return_value=conf), patch.object(
        token_validator, "get_remote_jwks", fetch
    ):
        with pytest.raises(HTTPException) as exc:
            await token_validator.validate_token(request)
    assert exc.value.status_code == 401
    fetch.assert_not_called()


async def test_git_option_injection_does_not_execute(tmp_path):
    marker = tmp_path / "executed"
    url = f"--upload-pack=touch {marker};"
    assert (await check_repo_access(url))["accessible"] is False
    assert (await clone_private_repo(str(tmp_path), url))[0] is False
    assert not marker.exists()


@pytest.mark.parametrize(
    "url,safe",
    [
        ("https://github.com/owner/repo", True),
        ("https://user:tok@gitlab.com/group/sub/repo.git", True),
        ("git@github.com:owner/repo.git", True),
        ("ssh://git@bitbucket.org/owner/repo.git", True),
        ("ssh://git@host:2222/owner/repo.git", True),
        ("ext::sh -c id", False),
        ("ssh://-oProxyCommand=id/x", False),
        ("git@-oProxyCommand=id:x/y", False),
        ("file:///etc", False),
        ("/etc", False),
    ],
)
def test_repo_url_allowlist(url, safe):
    assert is_safe_repo_url(url) is safe


def test_cors_rejects_arbitrary_tunnels():
    source = (Path(__file__).parent.parent / "main.py").read_text()
    pattern = re.search(r'^    allow_origin_regex=r"(.+)",$', source, re.M).group(1)
    assert not re.fullmatch(pattern, "https://evil.ngrok-free.app")
    assert not re.fullmatch(pattern, "https://01security.com.evil.com")
    assert re.fullmatch(pattern, "https://api-sandbox.01security.com")
