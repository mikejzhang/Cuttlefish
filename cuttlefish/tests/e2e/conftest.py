"""Fixtures for the end-to-end test: the pinned stand-in with a bug planted, and Docker.

The Docker fixtures come from the sandbox tests: `standin_source` skips (or, in CI,
fails) without Docker or the pinned stand-in, and every sandbox this run starts is
removed at the end. The checkpointer comes from the harness tests.
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

# Re-exported so pytest finds them here too.
from tests.harness.conftest import checkpointer as checkpointer
from tests.sandbox.conftest import (
    _remove_this_runs_sandboxes as _remove_this_runs_sandboxes,  # pyright: ignore[reportPrivateUsage]
)
from tests.sandbox.conftest import run_git, standin_pin
from tests.sandbox.conftest import standin_source as standin_source
from tests.sandbox.conftest import workspaces as workspaces

# The planted bug: the health check answers "okay" instead of "ok". The stand-in's own
# suite doesn't check the body, so it still passes, as a planted bug must (spec 10).
ROUTE = "src/app/api/health/route.ts"
CORRECT = '{ status: "ok" }'
BUGGY = '{ status: "okay" }'


@dataclass(frozen=True)
class Planted:
    repo: Path
    base: str  # the commit with the bug


@pytest.fixture
def planted(standin_source: Path, tmp_path: Path) -> Planted:
    """A clone of the pinned stand-in with the bug committed on top."""
    repo = tmp_path / "standin"
    subprocess.run(  # noqa: S603  (fixed git command in a test)
        ["git", "clone", "--quiet", str(standin_source), str(repo)],  # noqa: S607
        check=True,
    )
    run_git(repo, "checkout", "--quiet", "--detach", standin_pin().commit)
    run_git(repo, "config", "user.name", "Test")
    run_git(repo, "config", "user.email", "test@localhost")
    route = repo / ROUTE
    text = route.read_text()
    assert CORRECT in text, f"{ROUTE} no longer has {CORRECT}; update the planted bug"
    route.write_text(text.replace(CORRECT, BUGGY))
    run_git(repo, "commit", "--quiet", "-am", "Plant a bug: the health check says okay")
    return Planted(repo, run_git(repo, "rev-parse", "HEAD"))
