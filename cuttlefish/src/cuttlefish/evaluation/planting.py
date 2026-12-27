"""Planting a bug: the pinned target app with the bug in it, and no history.

    planted = await plant(source, lock.commit, bug, dest)
    planted.path         # the pipeline's repository: one commit, the buggy version
    planted.buggy        # that commit, which the pipeline starts from
    planted.pinned_path  # a separate clone at the pinned, correct version
    planted.pinned       # the pinned commit, found only in `pinned_path`

The pipeline's repository holds a single commit with a neutral message, made from the
pinned tree with the bug's patch applied. The working copy is a clone of it, `.git`
included, and the sandbox has git, so a parent commit or a telling message would hand
the agent the fix: the correct version must never reach that repository (#45). Scoring
and `check` read the correct version from the separate clone.

Every run plants into new folders, so no run sees another's changes (spec 10).
"""

import asyncio
import io
import tarfile
from dataclasses import dataclass
from pathlib import Path

from cuttlefish.evaluation.material import Bug
from cuttlefish.sandbox.git import GitError, git, git_bytes

AUTHOR = ("Cuttlefish evaluation", "eval@localhost")
MESSAGE = "Target app"  # says nothing about the bug
PINNED_SUFFIX = "-pinned"


class PlantError(Exception):
    """The target app couldn't be cloned, or the bug's patch doesn't apply."""


@dataclass(frozen=True)
class PlantedRepo:
    path: Path
    buggy: str
    pinned_path: Path
    pinned: str


async def clone_pinned(source: str, commit: str, dest: Path) -> Path:
    """Clone `source` (a path or URL) into `dest`, detached at `commit`. Git refuses a
    `dest` that already has files in it."""
    try:
        await git("clone", "--quiet", "--no-checkout", "--", source, str(dest))
        await git("checkout", "--quiet", "--detach", commit, cwd=dest)
    except GitError as error:
        raise PlantError(f"could not clone {source} at {commit[:12]}: {error}") from error
    await _set_author(dest)
    return dest


async def plant(source: str, pinned: str, bug: Bug, dest: Path) -> PlantedRepo:
    """Make the pipeline's repository in `dest`: the pinned tree with the bug's patch
    applied, as a single commit with no parent. The pinned clone it is made from is
    kept beside it, in `<dest>-pinned`."""
    pinned_path = await clone_pinned(source, pinned, dest.with_name(dest.name + PINNED_SUFFIX))
    tree = await git_bytes("archive", "--format=tar", pinned, cwd=pinned_path)
    await asyncio.to_thread(extract_archive, tree, dest)
    await git("init", "--quiet", "--initial-branch=main", cwd=dest)
    await _set_author(dest)
    # Patch the files before anything is staged: staging first would store the correct
    # versions as objects, which `git fsck` could still find.
    try:
        await git("apply", "--whitespace=nowarn", str(bug.patch.resolve()), cwd=dest)
    except GitError as error:
        raise PlantError(
            f"{bug.patch} doesn't apply to {pinned[:12]}: {error.stderr.strip()}"
        ) from error
    await git("add", "--all", cwd=dest)
    await git("commit", "--quiet", "-m", MESSAGE, cwd=dest)
    buggy = (await git("rev-parse", "HEAD", cwd=dest)).strip()
    return PlantedRepo(path=dest, buggy=buggy, pinned_path=pinned_path, pinned=pinned)


async def _set_author(repo: Path) -> None:
    for key, value in (("user.name", AUTHOR[0]), ("user.email", AUTHOR[1])):
        await git("config", "--local", key, value, cwd=repo)


def extract_archive(archive: bytes, folder: Path) -> None:
    """Unpack a `git archive` tar into `folder`, which must not exist yet."""
    folder.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(folder, filter="data")
