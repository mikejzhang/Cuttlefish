"""The API's mirror of the target app's repository (ARCHITECTURE.md 6, interface G).

A bare git repository at `settings.resolved_mirror_dir()`, holding the target app's
default branch as GitHub has it. The API fetches into it, as the GitHub App; the worker
reads from it (`CUTTLEFISH_TARGET_APP_SOURCE` points at it in deployment), so the
worker never talks to GitHub. Its `HEAD` names the default branch, so the worker's
`CUTTLEFISH_TARGET_APP_COMMIT=HEAD` means "the latest code".

    head = await refresh_mirror(settings)   # None without a configured GitHub App

The approve endpoint calls it before queueing a ticket for *Re-verifying*, and the
API's background task calls it periodically. Pushes of fix branches go through the
same lock (`mirror_lock`), so two git runs never write to the mirror at once.
"""

import asyncio
from pathlib import Path

from cuttlefish.config import Settings
from cuttlefish.github.app import GitHubApp, app_for
from cuttlefish.github.git import git_with_token
from cuttlefish.sandbox.git import git

__all__ = ["mirror_lock", "refresh_mirror"]

_locks: dict[tuple[Path, asyncio.AbstractEventLoop], asyncio.Lock] = {}


def mirror_lock(mirror: Path) -> asyncio.Lock:
    """The lock for writes to this mirror, in this event loop."""
    key = (mirror.resolve(), asyncio.get_running_loop())
    lock = _locks.get(key)
    if lock is None:
        lock = _locks[key] = asyncio.Lock()
    return lock


async def refresh_mirror(settings: Settings, *, app: GitHubApp | None = None) -> str | None:
    """Fetch the target app's default branch from GitHub into the mirror, creating the
    mirror if it doesn't exist, and return the branch's head commit. Without a
    configured GitHub App, do nothing and return None."""
    if not settings.github_configured:
        return None
    app = app or app_for(settings)
    branch = await app.default_branch()
    await git("check-ref-format", "--branch", branch)  # a name, never an option or a path
    url = settings.resolved_github_git_url()
    if url.startswith("-"):
        raise ValueError(f"Invalid CUTTLEFISH_GITHUB_GIT_URL {url!r}")
    mirror = settings.resolved_mirror_dir()
    async with mirror_lock(mirror):
        if not (mirror / "HEAD").is_file():
            mirror.mkdir(parents=True, exist_ok=True)
            await git("init", "--quiet", "--bare", cwd=mirror)
        ref = f"refs/heads/{branch}"
        # --update-shallow: from a shallow source (never GitHub, but a test's copy of a
        # shallow checkout), git would otherwise drop the branch and still succeed.
        await git_with_token(
            "fetch", "--quiet", "--no-tags", "--update-shallow", "--", url, f"+{ref}:{ref}",
            cwd=mirror, token=await app.token(),
        )  # fmt: skip
        await git("symbolic-ref", "HEAD", ref, cwd=mirror)
        return (await git("rev-parse", "--verify", f"{ref}^{{commit}}", cwd=mirror)).strip()
