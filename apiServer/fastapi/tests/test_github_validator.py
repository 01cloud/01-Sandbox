from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from scan_repository.github_validator import (
    _build_headers,
    parse_github_url,
    validate_github_repo,
)


def test_parse_github_url_formats():
    assert parse_github_url("https://github.com/01cloud/bb-aws") == (
        "01cloud",
        "bb-aws",
    )
    assert parse_github_url("https://github.com/01cloud/bb-aws.git/") == (
        "01cloud",
        "bb-aws",
    )
    assert parse_github_url("https://x-token@github.com/01cloud/bb-aws.git") == (
        "01cloud",
        "bb-aws",
    )
    assert parse_github_url("git@github.com:01cloud/bb-aws.git") == (
        "01cloud",
        "bb-aws",
    )
    assert parse_github_url("ssh://git@github.com:22/01cloud/bb-aws.git") == (
        "01cloud",
        "bb-aws",
    )


def test_parse_github_url_invalid_raises_400():
    for bad in ["not-a-url", "https://github.com/only-owner", ""]:
        with pytest.raises(HTTPException) as exc:
            parse_github_url(bad)
        assert exc.value.status_code == 400


def test_build_headers_with_and_without_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    h1 = _build_headers()
    assert "Authorization" not in h1

    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test123")
    h2 = _build_headers()
    assert h2["Authorization"] == "Bearer ghp_test123"


@pytest.mark.asyncio
async def test_validate_github_repo_success_and_failures():
    with patch(
        "scan_repository.private_clone.check_repo_access",
        new=AsyncMock(return_value={"accessible": True}),
    ):
        owner, repo = await validate_github_repo("https://github.com/01cloud/repo")
        assert (owner, repo) == ("01cloud", "repo")

    with patch(
        "scan_repository.private_clone.check_repo_access",
        new=AsyncMock(
            return_value={"accessible": False, "error": "Repository not found"}
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await validate_github_repo("https://github.com/01cloud/missing")
        assert exc.value.status_code == 404

    with patch(
        "scan_repository.private_clone.check_repo_access",
        new=AsyncMock(
            return_value={"accessible": False, "error": "Authentication failed"}
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await validate_github_repo("https://github.com/01cloud/private")
        assert exc.value.status_code == 400
