"""Fixtures for the sandbox and target app tests.

Tests here that don't need Docker run against small git repositories made in a
temporary folder. Each test gets its own workspaces directory.
"""

import os
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"
STANDIN_CONFIG = DATA / "standin.cuttlefish.yml"
STANDIN_PIN = Path(__file__).parent / "standin.toml"
# Default local clone of the stand-in: next to the Cuttlefish checkout.
DEFAULT_STANDIN = Path(__file__).parents[3].parent / "cuttlefish-standin"


@dataclass(frozen=True)
class StandinPin:
    repository: str
    commit: str


def standin_pin() -> StandinPin:
    data = tomllib.loads(STANDIN_PIN.read_text())
    return StandinPin(repository=data["repository"], commit=data["commit"])


def standin_path() -> Path:
    return Path(os.environ.get("CUTTLEFISH_TEST_STANDIN", DEFAULT_STANDIN))


def require_docker_tests() -> bool:
    return os.environ.get("CUTTLEFISH_REQUIRE_DOCKER_TESTS") == "1"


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


@dataclass(frozen=True)
class SourceRepo:
    path: Path
    first_commit: str
    second_commit: str


@pytest.fixture
def source_repo(tmp_path: Path) -> SourceRepo:
    """A small target app repository with two commits."""
    repo = tmp_path / "source"
    repo.mkdir()
    run_git(repo, "init", "--quiet", "--initial-branch=main")
    run_git(repo, "config", "user.name", "Test")
    run_git(repo, "config", "user.email", "test@localhost")
    (repo / ".cuttlefish.yml").write_text(STANDIN_CONFIG.read_text())
    (repo / "src").mkdir()
    (repo / "src" / "app.ts").write_text("export const answer = 41;\n")
    (repo / "package.json").write_text("{}\n")
    run_git(repo, "add", "--all")
    run_git(repo, "commit", "--quiet", "-m", "First")
    first = run_git(repo, "rev-parse", "HEAD")
    (repo / "src" / "app.ts").write_text("export const answer = 42;\n")
    run_git(repo, "commit", "--quiet", "-am", "Second")
    second = run_git(repo, "rev-parse", "HEAD")
    return SourceRepo(path=repo, first_commit=first, second_commit=second)
