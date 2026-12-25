"""Fixtures for the sandbox and target app tests.

Tests here that don't need Docker run against small git repositories made in a
temporary folder. Each test gets its own workspaces directory.
"""

import os
import socket
import subprocess
import tomllib
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import docker
import docker.errors
import pytest
import pytest_asyncio

from cuttlefish.sandbox import WorkingCopy, create_working_copy, remove_sandboxes
from cuttlefish.sandbox.container import RUN_ID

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


# --- Docker -----------------------------------------------------------------------------
#
# Tests marked `docker` need Docker and a clone of the stand-in that has the pinned
# commit (CUTTLEFISH_TEST_STANDIN, by default ../cuttlefish-standin next to this
# checkout). Without them they are skipped, unless CUTTLEFISH_REQUIRE_DOCKER_TESTS=1
# (as in CI), when they fail instead.


def _unavailable(reason: str) -> None:
    if require_docker_tests():
        pytest.fail(f"{reason} (CUTTLEFISH_REQUIRE_DOCKER_TESTS=1)")
    pytest.skip(reason)


def docker_unavailable() -> str | None:
    """Why Docker can't be reached, or None if it can.

    The Docker library leaks a socket when it can't connect, and the warning at exit
    fails the whole run (filterwarnings = error). So a local socket is tried first.
    """
    host = os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock")
    if host.startswith("unix://"):
        path = host.removeprefix("unix://")
        with socket.socket(socket.AF_UNIX) as probe:
            try:
                probe.connect(path)
            except OSError as error:
                return f"Docker is not available: no socket at {path} ({error})"
    try:
        client = docker.from_env()
        client.ping()
        client.close()
    except docker.errors.DockerException as error:
        return f"Docker is not available: {error}"
    return None


# Whether this session reached Docker, and so may have started sandboxes to remove.
_docker_reached = False


@pytest.fixture(scope="session")
def standin_source() -> Path:
    """A local clone of the stand-in that has the pinned commit, with Docker running."""
    global _docker_reached
    if reason := docker_unavailable():
        _unavailable(reason)
    _docker_reached = True
    repo, pin = standin_path(), standin_pin()
    try:
        run_git(repo, "cat-file", "-e", f"{pin.commit}^{{commit}}")
    except subprocess.CalledProcessError, FileNotFoundError, NotADirectoryError:
        _unavailable(f"no stand-in clone with commit {pin.commit[:12]} at {repo}")
    return repo


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _remove_this_runs_sandboxes() -> AsyncIterator[None]:
    yield
    if not _docker_reached:  # no sandboxes, and Docker may not be running
        return
    with suppress(docker.errors.DockerException):
        await remove_sandboxes(run=RUN_ID)


async def standin_working_copy(ticket_id: int, workspaces_dir: Path) -> WorkingCopy:
    """A working copy of the pinned stand-in in `workspaces_dir`."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CUTTLEFISH_WORKSPACES_DIR", str(workspaces_dir))
        return await create_working_copy(ticket_id, str(standin_path()), standin_pin().commit)


@pytest.fixture
async def standin_copy(standin_source: Path, workspaces: Path) -> WorkingCopy:
    return await standin_working_copy(1, workspaces)
