"""Fixtures for harness tests: a small target app in git, its working copy, and the
fake sandbox backend. No Docker, and no real model."""

import subprocess
from pathlib import Path

import pytest
import pytest_asyncio

from cuttlefish.sandbox import WorkingCopy, create_working_copy
from tests.harness.fakes import FakeBackend

STANDIN_CONFIG = Path(__file__).parents[1] / "sandbox" / "data" / "standin.cuttlefish.yml"

APP_FILES = {
    ".cuttlefish.yml": STANDIN_CONFIG.read_text(),
    "package.json": "{}\n",
    "src/app.ts": "export const answer = 41;\n",
    "src/db/schema.ts": "export const tables = [];\n",
    "tests/app.test.ts": "test('answer', () => expect(answer).toBe(41));\n",
    "e2e/flow.spec.ts": "test('flow', async () => {});\n",
}


def run_git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603  (fixed git commands in tests)
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture(autouse=True)
def workspaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "workspaces"
    monkeypatch.setenv("CUTTLEFISH_WORKSPACES_DIR", str(folder))
    return folder


@pytest.fixture
def app_repo(tmp_path: Path) -> Path:
    """A target app repository with one commit."""
    repo = tmp_path / "app"
    for name, content in APP_FILES.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    run_git(repo, "init", "--quiet", "--initial-branch=main")
    run_git(repo, "config", "user.name", "Test")
    run_git(repo, "config", "user.email", "test@localhost")
    run_git(repo, "add", "--all")
    run_git(repo, "commit", "--quiet", "-m", "The app")
    return repo


@pytest_asyncio.fixture
async def working_copy(app_repo: Path) -> WorkingCopy:
    return await create_working_copy(1, str(app_repo), "main")


@pytest.fixture
def backend() -> FakeBackend:
    return FakeBackend()
