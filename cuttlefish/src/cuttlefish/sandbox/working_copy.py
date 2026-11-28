"""Per-ticket git working copies of the target app (ARCHITECTURE.md 4.3).

Each ticket's code is a git working copy on a persistent volume. The harness commits
after every step that changes files, each checkpoint records that commit, and on resume
the working copy is reset to it.

    <workspaces_dir>/ticket-<id>/
        repo/        the working copy, on branch cuttlefish/ticket-<id>
        ...          scratch folders for sandboxes (test reports, checkouts at a commit)

The base commit, the target app commit the ticket started from, is kept in the copy as
the ref `refs/cuttlefish/base`, so `open_working_copy()` needs nothing else.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from cuttlefish.config import get_settings
from cuttlefish.sandbox.git import GitError, git
from cuttlefish.target_app import CONFIG_FILE, TargetAppConfig, parse_target_app_config

BASE_REF = "refs/cuttlefish/base"
AUTHOR_NAME = "Cuttlefish"
AUTHOR_EMAIL = "cuttlefish@localhost"

_COMMIT_ID = re.compile(r"^[0-9a-f]{40}$")


class WorkingCopyError(Exception):
    """A working copy can't be created, opened or moved as asked."""


def ticket_dir(ticket_id: int) -> Path:
    return get_settings().resolved_workspaces_dir() / f"ticket-{ticket_id}"


@dataclass(frozen=True)
class WorkingCopy:
    """A git working copy of the target app on disk, one per ticket."""

    path: Path
    base_commit: str  # the full commit ID the ticket started from

    @property
    def scratch_dir(self) -> Path:
        """A folder next to the working copy for files that mustn't be in it."""
        return self.path.parent

    async def head(self) -> str:
        return (await git("rev-parse", "HEAD", cwd=self.path)).strip()

    async def commit(self, message: str) -> str | None:
        """Commit every change, new files included. Returns the new commit's ID, or
        None when nothing changed."""
        await git("add", "--all", cwd=self.path)
        status = await git("status", "--porcelain", "--untracked-files=no", cwd=self.path)
        if not status.strip():
            return None
        await git("commit", "--quiet", "--no-verify", "-m", message, cwd=self.path)
        return await self.head()

    async def reset_to(self, commit: str) -> None:
        """Make the files exactly match `commit`, dropping later commits and any
        uncommitted or untracked changes. Ignored files (build output) are kept."""
        resolved = await _resolve_commit(self.path, commit)
        await git("reset", "--quiet", "--hard", resolved, cwd=self.path)
        await git("clean", "--quiet", "-ffd", cwd=self.path)

    async def config(self) -> TargetAppConfig:
        """The target app's configuration, read from the base commit, so changes in the
        working tree never alter the rules."""
        text = await git("show", f"{self.base_commit}:{CONFIG_FILE}", cwd=self.path)
        return parse_target_app_config(text, f"{CONFIG_FILE} at {self.base_commit[:12]}")


async def create_working_copy(ticket_id: int, source: str, commit: str) -> WorkingCopy:
    """Clone `source` (a local path or a URL) and check out `commit` on the ticket's
    own branch. Fails if the ticket already has a working copy."""
    folder = ticket_dir(ticket_id)
    repo = folder / "repo"
    if repo.exists():
        raise WorkingCopyError(f"ticket {ticket_id} already has a working copy at {repo}")
    folder.mkdir(parents=True, exist_ok=True)
    try:
        await git("clone", "--quiet", "--no-checkout", "--", source, str(repo))
    except GitError as error:
        raise WorkingCopyError(f"could not clone {source}: {error.stderr.strip()}") from error
    base = await _resolve_commit(repo, commit)
    # Nothing in the working copy may reach out on its own: the worker never talks to
    # GitHub (ARCHITECTURE.md 6).
    await git("remote", "remove", "origin", cwd=repo)
    for key, value in (
        ("user.name", AUTHOR_NAME),
        ("user.email", AUTHOR_EMAIL),
        ("core.hooksPath", "/dev/null"),
        ("commit.gpgsign", "false"),
    ):
        await git("config", "--local", key, value, cwd=repo)
    await git("checkout", "--quiet", "-B", f"cuttlefish/ticket-{ticket_id}", base, cwd=repo)
    await git("update-ref", BASE_REF, base, cwd=repo)
    return WorkingCopy(path=repo, base_commit=base)


async def open_working_copy(ticket_id: int) -> WorkingCopy:
    repo = ticket_dir(ticket_id) / "repo"
    if not (repo / ".git").is_dir():
        raise WorkingCopyError(f"ticket {ticket_id} has no working copy at {repo}")
    base = (await git("rev-parse", "--verify", BASE_REF, cwd=repo)).strip()
    return WorkingCopy(path=repo, base_commit=base)


async def _resolve_commit(repo: Path, commit: str) -> str:
    if commit.startswith("-"):
        raise WorkingCopyError(f"invalid commit {commit!r}")
    try:
        resolved = (await git("rev-parse", "--verify", f"{commit}^{{commit}}", cwd=repo)).strip()
    except GitError as error:
        raise WorkingCopyError(f"commit {commit!r} not found") from error
    if not _COMMIT_ID.match(resolved):
        raise WorkingCopyError(f"commit {commit!r} resolved to {resolved!r}")
    return resolved
