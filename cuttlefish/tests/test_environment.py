"""Tests read settings from the environment, not `.env` (tests/environment.py)."""

from pathlib import Path

import pytest

from cuttlefish.config import Settings
from tests.environment import DATABASE_URL, isolate_settings

OTHER_URL = "postgresql+psycopg://cuttlefish:cuttlefish@localhost:5432/elsewhere"


def test_a_env_file_in_the_working_folder_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("CUTTLEFISH_COOKIE_SECURE=false\nCUTTLEFISH_API_PORT=1\n")
    monkeypatch.chdir(tmp_path)
    settings = Settings()
    assert settings.cookie_secure is True
    assert settings.api_port == 8000


def test_the_environment_still_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CUTTLEFISH_API_PORT", "9123")
    assert Settings().api_port == 9123


def test_the_database_url_is_taken_from_the_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(f"{DATABASE_URL}={OTHER_URL}\nCUTTLEFISH_COOKIE_SECURE=false\n")
    monkeypatch.delenv(DATABASE_URL, raising=False)
    isolate_settings(env_file)
    settings = Settings()
    assert settings.database_url == OTHER_URL
    assert settings.cookie_secure is True


def test_the_environment_wins_over_the_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(f"{DATABASE_URL}={OTHER_URL}\n")
    monkeypatch.setenv(DATABASE_URL, "postgresql+psycopg://u:p@localhost:5432/mine")
    isolate_settings(env_file)
    assert Settings().database_name == "mine"
