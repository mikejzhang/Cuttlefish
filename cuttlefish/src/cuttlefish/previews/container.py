"""Preview containers: a running copy of the app for a verified commit (spec 7.6,
ARCHITECTURE.md 6, ADR-0006).

A preview runs from the same image as the ticket's sandbox, on its own copy of the
verified commit. Its main process builds the app, prepares its data (the seed data in
v1) and starts it on `APP_PORT`, with `CUTTLEFISH_PREVIEW=1` so the app's preview-only
login route exists (target app contract, section 3). A Docker health check on the app's
`health_path` says when it is ready; Traefik routes only to healthy containers.

Like the sandbox, a preview has:

- **no outbound network**: it joins only `settings.preview_network`, which must be an
  internal Docker network (no route out). Traefik joins it too, to reach the preview;
- **no secrets**: no host environment and no Docker socket, only the image's variables,
  the few set here and its own copy of the app;
- a read-only root file system, no capabilities, no privilege escalation, limits on
  memory, CPU and processes, and a lifetime after which it stops by itself.

It differs from the sandbox in that its main process is the app, run as the host user so
the files it writes belong to it, and it keeps running between calls.

The worker is the only process that calls these functions: only it has Docker access.
"""

import asyncio
import contextlib
import json
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

import docker
import docker.errors
from docker.models.containers import Container
from docker.types import Mount

from cuttlefish.config import Settings, get_settings
from cuttlefish.previews.data import PreviewDataSource
from cuttlefish.previews.folder import copy_commit, remove_folder
from cuttlefish.previews.names import container_name, preview_address
from cuttlefish.previews.routing import APP_PORT, traefik_labels
from cuttlefish.sandbox.container import APP_DIR, OWNER_LABEL, RUN_ID, RUN_LABEL, TICKET_LABEL
from cuttlefish.sandbox.image import ensure_image
from cuttlefish.sandbox.working_copy import WorkingCopy, ticket_dir
from cuttlefish.target_app import TargetAppConfig

PREVIEW_LABEL = "cuttlefish.preview"
FOLDER_LABEL = "cuttlefish.preview.folder"  # the host folder to remove with it
COMMIT_LABEL = "cuttlefish.preview.commit"
HEALTH_INTERVAL_S = 2
HEALTH_RETRIES = 3
KILL_GRACE_S = 10
LOG_LINES = 40


class PreviewError(Exception):
    """A preview could not be started."""


class PreviewState(StrEnum):
    """What Docker says about a preview's container."""

    STARTING = "starting"  # building, seeding or starting, not yet answering
    READY = "ready"  # its health check passes
    UNHEALTHY = "unhealthy"  # it stopped answering, or never did in time
    EXITED = "exited"  # its main process ended (a failed build, or its lifetime)
    MISSING = "missing"  # no such container


@dataclass(frozen=True)
class PreviewHealth:
    state: PreviewState
    exit_code: int | None = None  # set when EXITED


@dataclass(frozen=True)
class StartedPreview:
    container: str  # the container's name
    folder: Path  # the preview's copy of the app, removed with it


async def start_preview(
    *,
    ticket_id: int,
    copy: WorkingCopy,
    commit: str,
    data: PreviewDataSource,
    lifetime_s: int,
    name: str | None = None,
) -> StartedPreview:
    """Start a preview of `commit` from the ticket's working copy, and return once its
    container is running; `preview_health()` says when the app is ready.

    The container is called `name` (by default a new one from `container_name()`), so
    a caller can record the name before starting it. It stops by itself after
    `lifetime_s` seconds, in case the worker never stops it. If starting fails, nothing
    is left behind.
    """
    settings = get_settings()
    name = name or container_name(ticket_id, settings)
    folder = ticket_dir(ticket_id) / "previews" / name
    client = docker.from_env(timeout=settings.docker_timeout_s)
    container: Container | None = None
    try:
        await asyncio.to_thread(_check_network, client, settings.preview_network)
        config = await copy.config()
        image = await ensure_image(client, copy.path, copy.base_commit, config)
        await copy_commit(copy, commit, folder)
        options = container_options(
            name=name,
            ticket_id=ticket_id,
            address=preview_address(ticket_id, settings),
            commit=commit,
            folder=folder,
            config=config,
            data=data,
            lifetime_s=lifetime_s,
            settings=settings,
        )
        container = await asyncio.to_thread(client.containers.create, image, **options)
        await asyncio.to_thread(container.start)
    except BaseException:
        await asyncio.shield(_remove(client, container, folder))
        client.close()
        raise
    client.close()
    return StartedPreview(container=name, folder=folder)


def container_options(
    *,
    name: str,
    ticket_id: int,
    address: str,
    commit: str,
    folder: Path,
    config: TargetAppConfig,
    data: PreviewDataSource,
    lifetime_s: int,
    settings: Settings,
) -> dict[str, Any]:
    """The Docker options for a preview container (`containers.create`)."""
    script = " && ".join(
        (config.commands.build, data.command(config), f"exec {config.commands.start}")
    )
    probe = (
        f"fetch({json.dumps(f'http://127.0.0.1:{APP_PORT}{config.app.health_path}')})"
        ".then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"
    )
    return {
        # `timeout` ends the preview after its lifetime even if the worker never does.
        "command": ["timeout", "-k", str(KILL_GRACE_S), str(lifetime_s), "sh", "-c", script],
        "name": name,
        "hostname": "preview",
        "labels": {
            PREVIEW_LABEL: "1",
            OWNER_LABEL: settings.database_name,
            RUN_LABEL: RUN_ID,
            TICKET_LABEL: str(ticket_id),
            COMMIT_LABEL: commit,
            FOLDER_LABEL: str(folder),
            **traefik_labels(name, address, settings),
        },
        # Only what the app needs: nothing from the host's environment.
        "environment": {"PORT": str(APP_PORT), "CUTTLEFISH_PREVIEW": "1"},
        "mounts": [
            Mount(APP_DIR, str(folder), type="bind"),
            # node_modules from the image, copied into a fresh volume for this container.
            Mount(f"{APP_DIR}/node_modules", None, type="volume"),
        ],
        "working_dir": APP_DIR,
        "user": f"{os.getuid()}:{os.getgid()}",
        "network": settings.preview_network,
        "healthcheck": {
            "test": ["CMD", "node", "-e", probe],
            "interval": HEALTH_INTERVAL_S * 1_000_000_000,
            "timeout": HEALTH_INTERVAL_S * 1_000_000_000,
            "retries": HEALTH_RETRIES,
            # Failures while building and seeding don't count.
            "start_period": settings.preview_start_timeout_s * 1_000_000_000,
        },
        "read_only": True,
        # The container's own private tmpfs, not the host's /tmp.
        "tmpfs": {"/tmp": f"rw,exec,nosuid,size={settings.preview_tmp_size},mode=1777"},  # noqa: S108
        "mem_limit": settings.preview_memory,
        "memswap_limit": settings.preview_memory,
        "nano_cpus": int(settings.preview_cpus * 1e9),
        "pids_limit": settings.preview_pids,
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges"],
        "init": True,
    }


async def preview_health(name: str) -> PreviewHealth:
    def inspect() -> PreviewHealth:
        client = docker.from_env(timeout=get_settings().docker_timeout_s)
        try:
            attrs = cast(dict[str, Any], client.api.inspect_container(name))  # pyright: ignore[reportUnknownMemberType]
        except docker.errors.NotFound:
            return PreviewHealth(PreviewState.MISSING)
        finally:
            client.close()
        return health_from_state(cast(dict[str, Any], attrs.get("State") or {}))

    return await asyncio.to_thread(inspect)


def health_from_state(state: dict[str, Any]) -> PreviewHealth:
    """Read a container's `State` from `docker inspect`."""
    if state.get("Status") in ("exited", "dead"):
        code = state.get("ExitCode")
        return PreviewHealth(PreviewState.EXITED, code if isinstance(code, int) else None)
    if state.get("Status") != "running":
        return PreviewHealth(PreviewState.STARTING)
    health = cast(dict[str, Any], state.get("Health") or {})
    status: object = health.get("Status")
    match status:
        case "healthy":
            return PreviewHealth(PreviewState.READY)
        case "unhealthy":
            return PreviewHealth(PreviewState.UNHEALTHY)
        case _:
            return PreviewHealth(PreviewState.STARTING)


async def preview_logs(name: str, lines: int = LOG_LINES) -> str:
    """The end of a preview's output, for the owner when it fails."""

    def read() -> str:
        client = docker.from_env(timeout=get_settings().docker_timeout_s)
        try:
            container = client.containers.get(name)
            output: bytes = container.logs(tail=lines)  # pyright: ignore[reportUnknownMemberType, reportAssignmentType]
            return output.decode(errors="replace")
        except docker.errors.NotFound:
            return ""
        finally:
            client.close()

    return await asyncio.to_thread(read)


async def stop_preview(name: str) -> None:
    """Remove a preview's container and its copy of the app. Nothing happens if the
    container is already gone."""
    client = docker.from_env(timeout=get_settings().docker_timeout_s)
    try:
        try:
            container = await asyncio.to_thread(client.containers.get, name)
        except docker.errors.NotFound:
            return
        folder = (container.labels or {}).get(FOLDER_LABEL)
        await asyncio.shield(_remove(client, container, Path(folder) if folder else None))
    finally:
        client.close()


async def list_previews(*, owner: str | None = None, run: str | None = None) -> list[str]:
    """The names of the preview containers of one owner (a database name) or one run."""
    filters = _filters(owner=owner, run=run)

    def names() -> list[str]:
        client = docker.from_env(timeout=get_settings().docker_timeout_s)
        try:
            found = client.containers.list(all=True, filters={"label": filters})
            return sorted(container.name or "" for container in found)
        finally:
            client.close()

    return await asyncio.to_thread(names)


async def remove_previews(*, owner: str | None = None, run: str | None = None) -> int:
    """Remove the preview containers of one owner or one run, for clean-up after tests
    or a crashed worker. Returns how many were removed."""
    names = await list_previews(owner=owner, run=run)
    for name in names:
        await stop_preview(name)
    return len(names)


def _filters(*, owner: str | None, run: str | None) -> list[str]:
    if owner is None and run is None:
        raise ValueError("name an owner or a run")
    filters = [f"{PREVIEW_LABEL}=1"]
    if owner is not None:
        filters.append(f"{OWNER_LABEL}={owner}")
    if run is not None:
        filters.append(f"{RUN_LABEL}={run}")
    return filters


def _check_network(client: docker.DockerClient, name: str) -> None:
    """Refuse to start a preview unless its network exists and has no route out."""
    try:
        network = client.networks.get(name)
    except docker.errors.NotFound:
        raise PreviewError(
            f"there is no Docker network {name!r} for previews; "
            "start it with `docker compose -f deploy/compose.dev.yml up -d`"
        ) from None
    if not (network.attrs or {}).get("Internal"):
        raise PreviewError(
            f"the Docker network {name!r} is not internal, so previews could reach out"
        )


async def _remove(
    client: docker.DockerClient, container: Container | None, folder: Path | None
) -> None:
    if container is not None:

        def remove() -> None:
            with contextlib.suppress(docker.errors.NotFound):
                container.remove(force=True, v=True)

        await asyncio.to_thread(remove)
    if folder is not None:
        await remove_folder(folder)
