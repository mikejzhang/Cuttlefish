"""Fixtures for the preview tests.

The Docker fixtures come from the sandbox tests: `standin_source` skips (or, in CI,
fails) without Docker or the pinned stand-in. Each Docker test gets its own internal
network, so previews of tests running side by side never share one, and every preview
this run starts is removed at the end.
"""

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import suppress

import docker
import docker.errors
import pytest
import pytest_asyncio

import tests.sandbox.conftest as sandbox_fixtures
from cuttlefish.previews import remove_previews
from cuttlefish.sandbox.container import RUN_ID

# Re-exported so pytest finds them here too.
from tests.api.conftest import client as client
from tests.api.conftest import clock as clock
from tests.api.conftest import owner as owner
from tests.api.conftest import redactor as redactor
from tests.api.conftest import requester as requester
from tests.api.conftest import settings as settings
from tests.sandbox.conftest import (
    _remove_this_runs_sandboxes as _remove_this_runs_sandboxes,  # pyright: ignore[reportPrivateUsage]
)
from tests.sandbox.conftest import source_repo as source_repo
from tests.sandbox.conftest import standin_copy as standin_copy
from tests.sandbox.conftest import standin_source as standin_source
from tests.sandbox.conftest import workspaces as workspaces

NETWORK_PREFIX = "cuttlefish-test-previews"


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _remove_this_runs_previews() -> AsyncIterator[None]:
    yield
    if not sandbox_fixtures._docker_reached:  # pyright: ignore[reportPrivateUsage]
        return  # no previews, and Docker may not be running
    with suppress(docker.errors.DockerException):
        await remove_previews(run=RUN_ID)


def make_network(*, internal: bool = True) -> str:
    """A new Docker network with a unique name. Remove it with `remove_network()`."""
    name = f"{NETWORK_PREFIX}-{uuid.uuid4().hex[:12]}"
    client = docker.from_env()
    try:
        client.networks.create(name, driver="bridge", internal=internal)
    finally:
        client.close()
    return name


def remove_network(name: str) -> None:
    client = docker.from_env()
    try:
        with suppress(docker.errors.NotFound):
            client.networks.get(name).remove()
    finally:
        client.close()


@pytest.fixture
def preview_network(standin_source: object, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """This test's own internal network for previews, set as the preview network."""
    name = make_network()
    monkeypatch.setenv("CUTTLEFISH_PREVIEW_NETWORK", name)
    yield name
    remove_network(name)
