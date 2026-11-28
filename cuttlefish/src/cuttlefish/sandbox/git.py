"""Running git on the host, for working copies.

Git runs without a shell, with hooks switched off and signing disabled, so neither the
target app's repository nor the host's own git configuration can run code or block a
commit.
"""

import asyncio
from pathlib import Path

SAFE_OPTIONS = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "tag.gpgsign=false",
    "-c",
    "core.fsmonitor=false",
)


class GitError(Exception):
    """A git command failed."""

    def __init__(self, args: tuple[str, ...], returncode: int, stderr: str) -> None:
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(f"git {' '.join(args)} failed ({returncode}): {stderr.strip()}")


async def git(*args: str, cwd: Path | None = None, input: bytes | None = None) -> str:
    """Run git and return its standard output as text. Raises `GitError` on failure."""
    return (await git_bytes(*args, cwd=cwd, input=input)).decode()


async def git_bytes(*args: str, cwd: Path | None = None, input: bytes | None = None) -> bytes:
    process = await asyncio.create_subprocess_exec(
        "git",
        *SAFE_OPTIONS,
        *args,
        cwd=cwd,
        stdin=asyncio.subprocess.PIPE if input is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate(input)
    if process.returncode != 0:
        raise GitError(args, process.returncode or 1, stderr.decode(errors="replace"))
    return stdout
