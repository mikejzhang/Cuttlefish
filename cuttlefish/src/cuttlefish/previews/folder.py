"""A preview's own copy of the app's files (PLAN.md interface I).

A preview never runs in the ticket's working copy: building and seeding write files
there (build output, a database), and the working copy must stay exactly at the
verified commit. So the commit is copied, without its git history, into its own folder.
"""

import asyncio
import io
import shutil
import tarfile
from pathlib import Path

from cuttlefish.sandbox.git import git_bytes
from cuttlefish.sandbox.working_copy import WorkingCopy


async def copy_commit(copy: WorkingCopy, commit: str, folder: Path) -> None:
    """Write the files of `commit` in the working copy's repository to `folder`, which
    must not exist yet."""
    archive = await git_bytes("archive", "--format=tar", commit, cwd=copy.path)
    await asyncio.to_thread(_extract, archive, folder)


async def remove_folder(folder: Path) -> None:
    await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)


def _extract(archive: bytes, folder: Path) -> None:
    folder.mkdir(parents=True)  # fails if it exists
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(folder, filter="data")
