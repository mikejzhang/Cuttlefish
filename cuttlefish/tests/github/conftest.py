"""Fixtures for GitHub tests: the App's key, a fake GitHub with a local bare repository
as the remote, and settings pointing at both. No network."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from pydantic import SecretStr

from cuttlefish.config import Settings
from cuttlefish.github.app import GitHubApp, forget_app, register_app
from tests.github.fakes import API_URL, APP_ID, FakeGitHub, make_private_key, make_remote

APP_FILES = {"README.md": "The app\n", "src/app.ts": "export const answer = 41;\n"}


@pytest.fixture(scope="session")
def private_key() -> str:
    return make_private_key()


@pytest.fixture
def remote(tmp_path: Path) -> tuple[Path, str]:
    """The repository on "GitHub": a local bare repository, and its first commit."""
    return make_remote(tmp_path / "github", APP_FILES)


@pytest.fixture
def settings(tmp_path: Path, private_key: str, remote: tuple[Path, str]) -> Settings:
    return Settings(
        github_app_id=APP_ID,
        github_app_private_key=SecretStr(private_key),
        # Unique, so apps registered by concurrent tests never share a cache entry.
        github_repository=f"owner/app-{uuid.uuid4().hex[:8]}",
        github_webhook_secret=SecretStr("webhook-secret"),
        github_api_url=API_URL,
        github_git_url=str(remote[0]),
        mirror_dir=tmp_path / "mirror.git",
        workspaces_dir=tmp_path / "workspaces",
        portal_url="https://cuttlefish.example/",
    )


@pytest.fixture
def fake_github(settings: Settings, private_key: str, remote: tuple[Path, str]) -> FakeGitHub:
    assert settings.github_repository
    return FakeGitHub(
        repository=settings.github_repository, private_key=private_key, remote=remote[0]
    )


@pytest_asyncio.fixture
async def github_app(settings: Settings, fake_github: FakeGitHub) -> AsyncIterator[GitHubApp]:
    """The App, talking to the fake, and registered so `app_for(settings)` returns it."""
    app = GitHubApp(settings, client=fake_github.client(), clock=fake_github.clock)
    register_app(app)
    yield app
    forget_app(app)
    await app.aclose()
