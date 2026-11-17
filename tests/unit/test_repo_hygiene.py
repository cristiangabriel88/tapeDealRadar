"""Acceptance criterion 16: no secrets or runtime data in the repository."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def test_env_files_and_databases_are_ignored():
    for path in (".env", "var/retroradar.db", "deploy/retroradar.env"):
        assert _git("check-ignore", "--no-index", path).strip() == path


def test_env_example_is_not_ignored():
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", ".env.example"], cwd=ROOT, capture_output=True
    )
    assert result.returncode == 1


def test_no_env_file_is_tracked():
    tracked = _git("ls-files").splitlines()
    assert not [p for p in tracked if p.endswith(".env") or p.endswith(".db")]
