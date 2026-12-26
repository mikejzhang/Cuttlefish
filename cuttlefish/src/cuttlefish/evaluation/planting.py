"""Planting a bug: a fresh clone of the pinned target app with the bug committed on top.

    planted = await plant(source, lock.commit, bug, dest)
    planted.pinned   # the correct version
    planted.buggy    # the commit with the bug, which the pipeline starts from

Every run plants into a new folder, so no run sees another's changes (spec 10).
"""

from dataclasses import dataclass
from pathlib import Path

from cuttlefish.evaluation.material import Bug
from cuttlefish.sandbox.git import GitError, git

AUTHOR = ("Cuttlefish evaluation", "eval@localhost")


class PlantError(Exception):
    """The target app couldn't be cloned, or the bug's patch doesn't apply."""


@dataclass(frozen=True)
class PlantedRepo:
    path: Path
    pinned: str
    buggy: str


async def clone_pinned(source: str, commit: str, dest: Path) -> Path:
    """Clone `source` (a path or URL) into `dest`, detached at `commit`. Git refuses a
    `dest` that already has files in it."""
    try:
        await git("clone", "--quiet", "--no-checkout", "--", source, str(dest))
        await git("checkout", "--quiet", "--detach", commit, cwd=dest)
    except GitError as error:
        raise PlantError(f"could not clone {source} at {commit[:12]}: {error}") from error
    for key, value in (("user.name", AUTHOR[0]), ("user.email", AUTHOR[1])):
        await git("config", "--local", key, value, cwd=dest)
    return dest


async def plant(source: str, pinned: str, bug: Bug, dest: Path) -> PlantedRepo:
    """Clone the pinned commit into `dest` and commit the bug's patch on top."""
    repo = await clone_pinned(source, pinned, dest)
    try:
        await git("apply", "--index", "--whitespace=nowarn", str(bug.patch.resolve()), cwd=repo)
    except GitError as error:
        raise PlantError(
            f"{bug.patch} doesn't apply to {pinned[:12]}: {error.stderr.strip()}"
        ) from error
    await git("commit", "--quiet", "-m", f"Plant bug {bug.id}", cwd=repo)
    buggy = (await git("rev-parse", "HEAD", cwd=repo)).strip()
    return PlantedRepo(path=repo, pinned=pinned, buggy=buggy)
