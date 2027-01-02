"""Preview containers on the pinned stand-in: a preview starts from a verified commit,
answers its health check and the preview login, and can't reach the outside network
(spec 7.6 and 9, ARCHITECTURE.md 6, PLAN.md task 4.1)."""

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import docker
import pytest
import pytest_asyncio

from cuttlefish.config import get_settings
from cuttlefish.previews import (
    APP_PORT,
    PreviewError,
    PreviewState,
    SeedData,
    StartedPreview,
    list_previews,
    preview_health,
    preview_logs,
    start_preview,
    stop_preview,
)
from cuttlefish.sandbox import WorkingCopy
from cuttlefish.sandbox.container import RUN_ID
from tests.previews.conftest import make_network, remove_network
from tests.sandbox.conftest import run_git, standin_working_copy

pytestmark = pytest.mark.docker

ROUTE = "src/app/api/health/route.ts"
ORIGINAL = '{ status: "ok" }'
VERIFIED = '{ status: "verified" }'


@dataclass(frozen=True)
class RunningPreview:
    started: StartedPreview
    copy: WorkingCopy
    network: str


async def wait_until_ready(name: str) -> None:
    deadline = time.monotonic() + get_settings().preview_start_timeout_s
    while time.monotonic() < deadline:
        health = await preview_health(name)
        if health.state is PreviewState.READY:
            return
        if health.state is not PreviewState.STARTING:
            pytest.fail(f"the preview is {health}:\n{await preview_logs(name)}")
        await asyncio.sleep(2)
    pytest.fail(f"the preview wasn't ready in time:\n{await preview_logs(name)}")


@pytest_asyncio.fixture(scope="module")
async def running_preview(
    standin_source: Path, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[RunningPreview]:
    """One preview of a verified commit, ready, shared by the tests that only look at it.

    The verified commit changes what the health check says, so the tests can tell it
    runs that commit and not the base one.
    """
    workspaces = tmp_path_factory.mktemp("workspaces")
    copy = await standin_working_copy(1, workspaces)
    route = copy.path / ROUTE
    route.write_text(route.read_text().replace(ORIGINAL, VERIFIED))
    verified = await copy.commit("Verified change")
    assert verified is not None
    network = make_network()
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CUTTLEFISH_WORKSPACES_DIR", str(workspaces))
        patch.setenv("CUTTLEFISH_PREVIEW_NETWORK", network)
        started = await start_preview(
            ticket_id=1, copy=copy, commit=verified, data=SeedData(), lifetime_s=3600
        )
    try:
        await wait_until_ready(started.container)
        yield RunningPreview(started, copy, network)
    finally:
        await stop_preview(started.container)
        remove_network(network)


def container_attrs(name: str) -> dict[str, Any]:
    client = docker.from_env()
    try:
        return client.containers.get(name).attrs
    finally:
        client.close()


def fetch_inside(name: str, url: str) -> dict[str, Any]:
    """Fetch `url` from inside the preview, without following redirects."""
    script = (
        f"fetch({json.dumps(url)}, {{redirect: 'manual', signal: AbortSignal.timeout(5000)}})"
        ".then(async r => console.log(JSON.stringify({status: r.status,"
        " location: r.headers.get('location'), cookies: r.headers.getSetCookie(),"
        " body: await r.text()})),"
        " e => console.log(JSON.stringify({error: String(e.cause?.code ?? e.message)})))"
    )
    client = docker.from_env()
    try:
        result = client.containers.get(name).exec_run(["node", "-e", script])
    finally:
        client.close()
    output: bytes = result.output  # pyright: ignore[reportAssignmentType]
    return json.loads(output.decode().strip().splitlines()[-1])


def app_url(path: str) -> str:
    return f"http://127.0.0.1:{APP_PORT}{path}"


async def test_it_runs_the_verified_commit(running_preview: RunningPreview) -> None:
    health = fetch_inside(running_preview.started.container, app_url("/api/health"))
    assert health["status"] == 200
    assert json.loads(health["body"]) == {"status": "verified"}


async def test_it_never_runs_in_the_working_copy(running_preview: RunningPreview) -> None:
    copy = running_preview.copy
    assert not (copy.path / ".next").exists()
    assert not (copy.path / "data").exists()
    assert run_git(copy.path, "status", "--porcelain") == ""
    assert (running_preview.started.folder / ".next").is_dir()  # built in its own folder


async def test_the_preview_login_signs_in_a_seeded_account(running_preview: RunningPreview) -> None:
    login = fetch_inside(running_preview.started.container, app_url("/cuttlefish/preview-login"))
    assert login["status"] in (302, 303, 307)
    assert login["location"] == app_url("/")
    assert any("session-token=" in cookie for cookie in login["cookies"])


async def test_there_is_no_outbound_network(running_preview: RunningPreview) -> None:
    name = running_preview.started.container
    for url in ("https://example.com", "http://1.1.1.1"):
        assert "error" in fetch_inside(name, url), url
    networks = container_attrs(name)["NetworkSettings"]["Networks"]
    assert list(networks) == [running_preview.network]
    client = docker.from_env()
    try:
        assert client.networks.get(running_preview.network).attrs["Internal"] is True
    finally:
        client.close()


async def test_there_are_no_secrets(running_preview: RunningPreview) -> None:
    attrs = container_attrs(running_preview.started.container)
    client = docker.from_env()
    try:
        image_env = set(client.images.get(attrs["Image"]).attrs["Config"]["Env"] or [])
    finally:
        client.close()
    added = {line.split("=", 1)[0] for line in set(attrs["Config"]["Env"]) - image_env}
    assert added == {"PORT", "CUTTLEFISH_PREVIEW"}
    mounts = {mount["Destination"] for mount in attrs["Mounts"]}
    assert mounts == {"/app", "/app/node_modules"}  # no Docker socket, nothing else


async def test_the_container_is_locked_down(running_preview: RunningPreview) -> None:
    attrs = container_attrs(running_preview.started.container)
    host = attrs["HostConfig"]
    assert host["ReadonlyRootfs"] is True
    assert host["CapDrop"] == ["ALL"]
    assert host["SecurityOpt"] == ["no-new-privileges"]
    assert host["Privileged"] is False
    assert not host["PortBindings"]  # reached only through Traefik
    assert attrs["Config"]["User"] == f"{os.getuid()}:{os.getgid()}"


async def test_stopping_removes_the_container_and_its_folder(
    standin_copy: WorkingCopy, preview_network: str
) -> None:
    started = await start_preview(
        ticket_id=1,
        copy=standin_copy,
        commit=standin_copy.base_commit,
        data=SeedData(),
        lifetime_s=600,
    )
    assert started.container in await list_previews(run=RUN_ID)
    assert started.folder.is_dir()

    await stop_preview(started.container)
    await stop_preview(started.container)  # already gone: no error

    assert started.container not in await list_previews(run=RUN_ID)
    assert (await preview_health(started.container)).state is PreviewState.MISSING
    assert not started.folder.exists()


@pytest.mark.parametrize("network", ["missing", "with a route out"])
async def test_it_refuses_a_network_that_could_reach_out(
    standin_copy: WorkingCopy, monkeypatch: pytest.MonkeyPatch, workspaces: Path, network: str
) -> None:
    name = make_network(internal=False) if network == "with a route out" else "no-such-network"
    monkeypatch.setenv("CUTTLEFISH_PREVIEW_NETWORK", name)
    before = await list_previews(run=RUN_ID)
    try:
        with pytest.raises(PreviewError, match=name):
            await start_preview(
                ticket_id=1,
                copy=standin_copy,
                commit=standin_copy.base_commit,
                data=SeedData(),
                lifetime_s=600,
            )
    finally:
        remove_network(name)
    assert await list_previews(run=RUN_ID) == before
    assert not (workspaces / "ticket-1" / "previews").exists()
