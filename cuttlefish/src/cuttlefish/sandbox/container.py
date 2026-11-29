"""The sandbox container: where the target app's commands and tests run
(ARCHITECTURE.md 6, ADR-0006).

One container per sandbox, started from the target app commit's image with the working
copy mounted at /app, and removed when the `start_sandbox()` block ends. It has:

- **no network**: `network_mode="none"`, only the loopback interface (spec section 9);
- **no secrets**: no host environment, no Docker socket, nothing but the image's
  variables and the working copy;
- **protected paths mounted read-only** on top of the working copy, so commands cannot
  change them either (the second of the three defences in ARCHITECTURE.md 5);
- a read-only root file system, no capabilities, no privilege escalation, and limits on
  memory, CPU, processes and lifetime.

Commands run as the host user so files they create belong to it. After each command,
every process it left behind is killed, so nothing runs between tool calls.
"""

import asyncio
import os
import shutil
import time
import uuid
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import docker
import docker.errors
from docker.models.containers import Container
from docker.types import Mount

from cuttlefish.config import get_settings
from cuttlefish.sandbox.files import FileOperations, SearchMatch, WritePolicy
from cuttlefish.sandbox.git import GitError, git
from cuttlefish.sandbox.image import ensure_image
from cuttlefish.sandbox.testing import TestRun, TestTarget, build_test_command, read_report
from cuttlefish.sandbox.working_copy import WorkingCopy
from cuttlefish.target_app import ALWAYS_PROTECTED, PathRules, TargetAppConfig

APP_DIR = "/app"
OUTPUT_DIR = "/cuttlefish-out"  # a host folder for files the host reads back (test reports)
NAME_PREFIX = "cuttlefish-sandbox"
SANDBOX_LABEL = "cuttlefish.sandbox"
OWNER_LABEL = "cuttlefish.owner"
RUN_LABEL = "cuttlefish.run"
TICKET_LABEL = "cuttlefish.ticket"
KILL_GRACE_S = 5
HOST_TIMEOUT_MARGIN_S = 30

# This process's run. Clean-up removes only its own containers, so test runs and workers
# side by side never touch each other's.
RUN_ID = uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    output: str  # standard output and error together, the middle cut if too long
    timed_out: bool
    duration_ms: int


class SandboxError(Exception):
    """The sandbox could not be started or used."""


class Sandbox:
    """A running sandbox. Create it with `start_sandbox()`."""

    def __init__(
        self,
        *,
        client: docker.DockerClient,
        container: Container,
        root: Path,
        config: TargetAppConfig,
        policy: WritePolicy,
        working_copy: WorkingCopy | None,
        output_dir: Path,
    ) -> None:
        self._client = client
        self._container = container
        self._root = root
        self.config = config
        self.policy = policy
        self._working_copy = working_copy
        self.output_dir = output_dir  # mounted at OUTPUT_DIR
        self._files = FileOperations(root, config.rules, policy)

    @property
    def name(self) -> str:
        return self._container.name or ""

    @property
    def root(self) -> Path:
        """The folder on the host mounted at /app."""
        return self._root

    async def list_files(self, path: str = ".") -> list[str]:
        return await self._files.list_files(path)

    async def read_file(self, path: str) -> str:
        return await self._files.read_file(path)

    async def search(self, pattern: str, path: str = ".") -> list[SearchMatch]:
        return await self._files.search(pattern, path)

    async def write_file(self, path: str, content: str) -> None:
        await self._files.write_file(path, content)

    async def edit_file(self, path: str, old: str, new: str) -> None:
        await self._files.edit_file(path, old, new)

    async def run_command(
        self, command: str, timeout_s: int, env: dict[str, str] | None = None
    ) -> CommandResult:
        """Run a shell command in /app. It is stopped after `timeout_s` seconds, and
        every process it leaves behind is killed when it ends."""
        if timeout_s < 1:
            raise ValueError("timeout_s must be at least 1")
        argv = ["timeout", "-k", str(KILL_GRACE_S), str(timeout_s), "sh", "-c", command]
        started = time.monotonic()
        host_timeout = timeout_s + KILL_GRACE_S + HOST_TIMEOUT_MARGIN_S
        try:
            exit_code, output = await asyncio.wait_for(
                asyncio.to_thread(self._exec, argv, env or {}), host_timeout
            )
        except TimeoutError:
            exit_code, output = 124, ""
        finally:
            await self._kill_leftovers()
        duration_ms = int((time.monotonic() - started) * 1000)
        # GNU timeout exits 124 after its signal, 137 if it had to kill.
        timed_out = exit_code in (124, 137) and duration_ms >= timeout_s * 1000
        if timed_out:
            output += f"\n[stopped: the command ran for more than {timeout_s} seconds]"
        return CommandResult(exit_code, output, timed_out, duration_ms)

    async def run_tests(self, target: TestTarget) -> TestRun:
        """Run unit tests, end-to-end tests or one end-to-end test file, with
        per-test results."""
        command = build_test_command(self.config.commands, target, OUTPUT_DIR)
        timeout = get_settings().sandbox_test_timeout_s
        result = await self.run_command(command.command, timeout, env=command.env)
        results, errors = read_report(command, self.output_dir, APP_DIR)
        return TestRun(
            target=target,
            exit_code=result.exit_code,
            timed_out=result.timed_out,
            duration_ms=result.duration_ms,
            output=result.output,
            results=results,
            report_errors=errors,
        )

    async def commit(self, message: str) -> str | None:
        return await self._require_working_copy().commit(message)

    async def reset_to(self, commit: str) -> None:
        await self._require_working_copy().reset_to(commit)

    def _require_working_copy(self) -> WorkingCopy:
        if self._working_copy is None:
            raise SandboxError("this sandbox is not on a working copy")
        return self._working_copy

    def _exec(self, argv: list[str], env: dict[str, str]) -> tuple[int, str]:
        api = self._client.api
        limit = get_settings().sandbox_output_limit_bytes
        exec_id: str = api.exec_create(  # pyright: ignore[reportUnknownMemberType]
            self._container.id, argv, user=_host_user(), workdir=APP_DIR, environment=env
        )["Id"]
        output = _CappedOutput(limit)
        stream = api.exec_start(exec_id, stream=True)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        with _closing_exec_stream(stream):  # pyright: ignore[reportUnknownArgumentType]
            for chunk in stream:  # pyright: ignore[reportUnknownVariableType]
                output.add(chunk)  # pyright: ignore[reportUnknownArgumentType]
        exit_code = api.exec_inspect(exec_id)["ExitCode"]  # pyright: ignore[reportUnknownMemberType]
        return (exit_code if isinstance(exit_code, int) else 1), output.text()

    async def _kill_leftovers(self) -> None:
        # kill(-1) reaches every process this user may signal, apart from the caller.
        # The container's own processes run as root, so they are untouched.
        with suppress(docker.errors.APIError):
            await asyncio.to_thread(self._exec, ["sh", "-c", "kill -9 -1 2>/dev/null; true"], {})


@asynccontextmanager
async def start_sandbox(copy: WorkingCopy, policy: WritePolicy) -> AsyncGenerator[Sandbox]:
    """Start a sandbox on a ticket's working copy, with the stage's write policy.

    async with start_sandbox(copy, WritePolicy.IMPLEMENT) as sandbox:
        result = await sandbox.run_command("pnpm lint", timeout_s=120)
    """
    config = await copy.config()
    async with open_sandbox(
        root=copy.path,
        repo=copy.path,
        image_commit=copy.base_commit,
        config=config,
        policy=policy,
        working_copy=copy,
    ) as sandbox:
        yield sandbox


@asynccontextmanager
async def open_sandbox(
    *,
    root: Path,
    repo: Path,
    image_commit: str,
    config: TargetAppConfig,
    policy: WritePolicy,
    working_copy: WorkingCopy | None,
) -> AsyncGenerator[Sandbox]:
    """Start a sandbox on any folder of the target app's files, with the image for
    `image_commit` (found in the git repository `repo`)."""
    settings = get_settings()
    client = docker.from_env(timeout=settings.docker_timeout_s)
    name = f"{NAME_PREFIX}-{uuid.uuid4().hex[:12]}"
    output_dir = root.parent / "sandbox-output" / name
    container: Container | None = None
    try:
        image = await ensure_image(client, repo, image_commit, config)
        output_dir.mkdir(parents=True)
        output_dir.chmod(0o777)
        if policy is WritePolicy.SPECIFY:
            (root / config.rules.acceptance_tests_dir).mkdir(parents=True, exist_ok=True)
        mounts = await sandbox_mounts(root, config, policy, output_dir)
        container = await asyncio.to_thread(
            _create_container, client, image, name, mounts, _ticket_label(root)
        )
        await asyncio.to_thread(container.start)
        yield Sandbox(
            client=client,
            container=container,
            root=root,
            config=config,
            policy=policy,
            working_copy=working_copy,
            output_dir=output_dir,
        )
    finally:
        # Removal must finish even if the caller is being cancelled.
        await asyncio.shield(asyncio.to_thread(_remove, client, container, output_dir))


async def remove_sandboxes(*, run: str | None = None, owner: str | None = None) -> int:
    """Remove the sandbox containers of one run or one owner (a database name), for
    clean-up after tests or a crashed worker. Returns how many were removed."""
    if run is None and owner is None:
        raise ValueError("name a run or an owner")
    filters = [f"{SANDBOX_LABEL}=1"]
    if run is not None:
        filters.append(f"{RUN_LABEL}={run}")
    if owner is not None:
        filters.append(f"{OWNER_LABEL}={owner}")

    def remove() -> int:
        client = docker.from_env(timeout=get_settings().docker_timeout_s)
        try:
            containers = client.containers.list(all=True, filters={"label": filters})
            for container in containers:
                with suppress(docker.errors.NotFound):
                    container.remove(force=True, v=True)
            return len(containers)
        finally:
            client.close()

    return await asyncio.to_thread(remove)


async def read_only_paths(root: Path, config: TargetAppConfig, policy: WritePolicy) -> list[str]:
    """The existing paths to mount read-only, relative to `root`.

    A folder covered by a `folder/**` pattern is mounted whole, so nothing can be
    created in it either. Other protected files are mounted one by one. New files that
    match a protected pattern elsewhere can't be stopped by a mount; verify's diff check
    catches those. Ignored files (build output) and symbolic links are left out: a link
    would be followed on the host, which could expose a host file to the container.
    """
    rules = config.rules
    include_acceptance = policy.protects_acceptance_tests()
    patterns = ALWAYS_PROTECTED + rules.protected
    if include_acceptance:
        patterns += rules.acceptance_tests_patterns
    whole_folders = tuple(pattern[:-3] for pattern in patterns if pattern.endswith("/**"))
    ignored = await _ignored(root)
    return await asyncio.to_thread(
        _walk_read_only, root, rules, include_acceptance, whole_folders, ignored
    )


def _walk_read_only(
    root: Path,
    rules: PathRules,
    include_acceptance: bool,
    whole_folders: tuple[str, ...],
    ignored: set[str],
) -> list[str]:
    found: list[str] = []
    for current, folders, files in os.walk(root):
        base = Path(current).relative_to(root)
        descend: list[str] = []
        for folder in sorted(folders):
            rel = (base / folder).as_posix()
            if rel in ignored or (root / rel).is_symlink():
                continue
            if any(PurePosixPath(rel).full_match(pattern) for pattern in whole_folders):
                found.append(rel)
            else:
                descend.append(folder)
        folders[:] = descend
        for file in sorted(files):
            rel = (base / file).as_posix()
            if rel in ignored or (root / rel).is_symlink():
                continue
            if rules.is_protected(rel, include_acceptance_tests=include_acceptance):
                found.append(rel)
    return found


async def sandbox_mounts(
    root: Path, config: TargetAppConfig, policy: WritePolicy, output_dir: Path
) -> list[Mount]:
    mounts = [
        Mount(APP_DIR, str(root), type="bind"),
        # node_modules from the image, copied into a fresh volume for this container.
        Mount(f"{APP_DIR}/node_modules", None, type="volume"),
        Mount(OUTPUT_DIR, str(output_dir), type="bind"),
    ]
    for rel in await read_only_paths(root, config, policy):
        mounts.append(Mount(f"{APP_DIR}/{rel}", str(root / rel), type="bind", read_only=True))
    if policy is WritePolicy.SPECIFY:
        # The one writable place inside a protected folder (usually e2e/).
        folder = config.rules.acceptance_tests_dir
        mounts.append(Mount(f"{APP_DIR}/{folder}", str(root / folder), type="bind"))
    return mounts


def _create_container(
    client: docker.DockerClient, image: str, name: str, mounts: list[Mount], ticket: str
) -> Container:
    settings = get_settings()
    options: dict[str, Any] = {
        "command": ["sleep", str(settings.sandbox_lifetime_s)],
        "name": name,
        "hostname": "sandbox",
        "labels": {
            SANDBOX_LABEL: "1",
            OWNER_LABEL: settings.database_name,
            RUN_LABEL: RUN_ID,
            TICKET_LABEL: ticket,
        },
        "mounts": mounts,
        "working_dir": APP_DIR,
        "user": "0:0",  # only the main process; commands run as the host user
        "network_mode": "none",
        "read_only": True,
        # The container's own private tmpfs, not the host's /tmp.
        "tmpfs": {"/tmp": f"rw,exec,nosuid,size={settings.sandbox_tmp_size},mode=1777"},  # noqa: S108
        "shm_size": settings.sandbox_shm,
        "mem_limit": settings.sandbox_memory,
        "memswap_limit": settings.sandbox_memory,
        "nano_cpus": int(settings.sandbox_cpus * 1e9),
        "pids_limit": settings.sandbox_pids,
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges"],
        "init": True,
    }
    return client.containers.create(image, **options)


def _remove(client: docker.DockerClient, container: Container | None, output_dir: Path) -> None:
    try:
        if container is not None:
            with suppress(docker.errors.NotFound):
                container.remove(force=True, v=True)
    finally:
        client.close()
        shutil.rmtree(output_dir, ignore_errors=True)


async def _ignored(root: Path) -> set[str]:
    if not (root / ".git").exists():
        return set()
    try:
        output = await git(
            "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory",
            cwd=root,
        )  # fmt: skip
    except GitError:
        return set()
    return {name.rstrip("/") for name in output.split("\0") if name}


def _ticket_label(root: Path) -> str:
    for part in reversed(root.parts):
        if part.startswith("ticket-"):
            return part.removeprefix("ticket-")
    return ""


@contextmanager
def _closing_exec_stream(stream: object) -> Generator[None]:
    """Close an exec output stream's connection when done.

    docker-py hijacks the HTTP connection for exec output and never closes its socket,
    which leaks one file descriptor per command until garbage collection (and a
    ResourceWarning). Close the response, then the socket under it.
    """
    response = getattr(stream, "_response", None)
    fp = getattr(getattr(getattr(response, "raw", None), "_fp", None), "fp", None)
    sock = getattr(getattr(fp, "raw", None), "_sock", None)
    try:
        yield
    finally:
        with suppress(Exception):
            close = getattr(response, "close", None)
            if callable(close):
                close()
        with suppress(Exception):
            close = getattr(sock, "close", None)
            if callable(close):
                close()


def _host_user() -> str:
    return f"{os.getuid()}:{os.getgid()}"


class _CappedOutput:
    """Keeps the first and last `limit / 2` bytes of a stream."""

    def __init__(self, limit: int) -> None:
        self._half = max(limit // 2, 1)
        self._head = bytearray()
        self._tail = bytearray()
        self._dropped = 0

    def add(self, chunk: bytes) -> None:
        room = self._half - len(self._head)
        if room > 0:
            self._head += chunk[:room]
            chunk = chunk[room:]
        if chunk:
            self._tail += chunk
            excess = len(self._tail) - self._half
            if excess > 0:
                del self._tail[:excess]
                self._dropped += excess

    def text(self) -> str:
        head = self._head.decode(errors="replace")
        tail = self._tail.decode(errors="replace")
        if self._dropped:
            return f"{head}\n[... {self._dropped} bytes of output left out ...]\n{tail}"
        return head + tail
