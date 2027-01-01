import json
import os
from unittest.mock import AsyncMock, patch

import pytest
from scan_repository.language_detector import (
    _local_walk,
    _parse_tokei,
    detect_languages,
)
from scan_repository.models import DetectionTool


def test_local_walk_detects_all_languages_and_skips_ignored_dirs(tmp_path):
    files = {
        "app.py": "Python",
        "main.go": "Go",
        "App.java": "Java",
        "index.ts": "TypeScript",
        "lib.rs": "Rust",
        "deploy.sh": "Shell",
        "engine.cpp": "C++",
        "script.rb": "Ruby",
        "main.tf": "Terraform",
        "k8s.yaml": "YAML",
        "Dockerfile": "Dockerfile",
        "Jenkinsfile": "Groovy",
        "Makefile": "Make",
    }
    for fname in files:
        (tmp_path / fname).write_text("sample")

    # Ignored directories must not be scanned
    for ignored in (".git", "node_modules", "__pycache__", ".venv"):
        d = tmp_path / ignored
        d.mkdir()
        (d / "ignored.py").write_text("x = 1")

    detected = _local_walk(str(tmp_path))
    for fname, expected_lang in files.items():
        assert expected_lang in detected
        assert any(p.endswith(fname) for p in detected[expected_lang])

    assert all("ignored.py" not in p for p in detected.get("Python", []))


def test_local_walk_empty_repo(tmp_path):
    assert _local_walk(str(tmp_path)) == {}


def test_parse_tokei_valid_and_invalid_json(tmp_path):
    py_file = tmp_path / "main.py"
    py_file.write_text("print(1)\n")

    tokei_json = json.dumps(
        {
            "Python": {"reports": [{"name": "main.py"}]},
            "Total": {"reports": []},
        }
    )
    parsed = _parse_tokei(tokei_json, str(tmp_path))
    assert parsed == {"Python": [os.path.join(str(tmp_path), "main.py")]}

    assert _parse_tokei("{invalid-json", str(tmp_path)) == {}


@pytest.mark.asyncio
async def test_detect_languages_falls_back_to_tokei(tmp_path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / "main.py").write_text("print(1)\n")

    tokei_out = json.dumps({"Python": {"reports": [{"name": "main.py"}]}})

    async def fake_exec(sandbox_id, command, timeout=60.0):
        if command[0] == "linguist":
            return "", "not installed", 127
        if command[0] == "tokei":
            return tokei_out, "", 0
        return "", "", 1

    with patch(
        "scan_repository.language_detector._repo_path", return_value=str(repo_dir)
    ):
        with patch(
            "scan_repository.language_detector.exec_in_sandbox",
            new=AsyncMock(side_effect=fake_exec),
        ):
            langs, tool = await detect_languages("sbx-1")

    assert tool == DetectionTool.TOKEI
    assert "Python" in langs
