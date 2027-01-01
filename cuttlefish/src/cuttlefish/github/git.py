"""Running git with the GitHub App's installation token.

The token reaches git only through environment variables, as an `http.extraHeader`
setting (`GIT_CONFIG_COUNT` and friends), so it never appears in a URL, in git's
arguments (visible to every process on the machine) or in a file (task 4.7). Git is
told never to prompt for credentials.

Like `cuttlefish.sandbox.git`, git runs without a shell, with hooks and signing off.
"""

import asyncio
import base64
import os
from pathlib import Path

from cuttlefish.sandbox.git import SAFE_OPTIONS, GitError

__all__ = ["git_with_token", "token_env"]


def token_env(token: str | None) -> dict[str, str]:
    """The environment for a git run: the host's, without prompts, and with the token
    as an HTTP header if there is one."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    if token is not None:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env |= {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        }
    return env


async def git_with_token(
    *args: str,
    cwd: Path | None = None,
    token: str | None,
    input: bytes | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """Run git with the token (None for a local run) and any extra environment
    variables, and return its standard output. Raises `GitError`, whose message has
    git's arguments and error output, never the token."""
    process = await asyncio.create_subprocess_exec(
        "git",
        *SAFE_OPTIONS,
        *args,
        cwd=cwd,
        env=token_env(token) | (env or {}),
        stdin=asyncio.subprocess.PIPE if input is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate(input)
    if process.returncode != 0:
        raise GitError(args, process.returncode or 1, stderr.decode(errors="replace"))
    return stdout.decode()
