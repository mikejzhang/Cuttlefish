"""A preview through the real Traefik (PLAN.md task 4.2): reached with a portal session
and the login check, signed in to a seeded account, and refused without a pass.

Needs what the other Docker tests need, plus Traefik from deploy/compose.dev.yml on
`127.0.0.1:$CUTTLEFISH_PREVIEW_PORT` (default 8080) and its `cuttlefish-previews`
network. Each test gets its own preview domain, so runs side by side on the one
Traefik never share an address.
"""

import asyncio
import os
import socket
import sys
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
import pytest_asyncio
import uvicorn
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api import create_app
from cuttlefish.api.redaction import Redactor
from cuttlefish.config import Settings
from cuttlefish.db.models import Preview, PreviewStatus
from cuttlefish.previews import stop_preview
from cuttlefish.previews.backend import DockerPreviewBackend
from cuttlefish.previews.tokens import COOKIE_NAME, LOGIN_PATH
from cuttlefish.worker.previews import PreviewDeps, preview_step
from tests.api.tokens import KEY, sign
from tests.lifecycle.helpers import TO_PREVIEW_READY, new_ticket, walk
from tests.sandbox.conftest import require_docker_tests, standin_working_copy

pytestmark = pytest.mark.docker

TRAEFIK_PORT = int(os.environ.get("CUTTLEFISH_PREVIEW_PORT", "8080"))
TRAEFIK = f"http://127.0.0.1:{TRAEFIK_PORT}"
PORTAL = "http://portal.test"
# On Linux, Traefik reaches the host on the Docker bridge, so the API must listen there
# too; Docker Desktop forwards to the host's loopback.
API_HOST = "0.0.0.0" if sys.platform == "linux" else "127.0.0.1"  # noqa: S104


@pytest.fixture
def traefik(standin_source: Path) -> str:
    try:
        httpx.get(TRAEFIK, timeout=2)
    except httpx.HTTPError as error:
        reason = f"Traefik isn't running on {TRAEFIK} ({error}); start deploy/compose.dev.yml"
        if require_docker_tests():
            pytest.fail(reason)
        pytest.skip(reason)
    return TRAEFIK


@pytest.fixture
def listening() -> socket.socket:
    """The API's socket, bound before the app is made, so its port can go in the settings."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((API_HOST, 0))
    return sock


@pytest.fixture
def settings(listening: socket.socket, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Settings for the API and the worker. The preview container reads its labels from
    the environment, so both are set there."""
    port = listening.getsockname()[1]
    env = {
        "CUTTLEFISH_PREVIEW_DOMAIN": f"t{uuid.uuid4().hex[:12]}.localhost",
        "CUTTLEFISH_PREVIEW_AUTH_URL": f"http://host.docker.internal:{port}",
        "CUTTLEFISH_PREVIEW_PUBLIC_PORT": str(TRAEFIK_PORT),
        "CUTTLEFISH_PORTAL_URL": PORTAL,
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return Settings(
        identity_key=SecretStr(KEY),
        session_secret=SecretStr("test-session-secret-at-least-32-bytes"),
        cookie_secure=False,
    )


@pytest_asyncio.fixture
async def api(
    settings: Settings,
    listening: socket.socket,
    session_factory: async_sessionmaker[AsyncSession],
    redactor: Redactor,
) -> AsyncIterator[httpx.AsyncClient]:
    """The API served by uvicorn, where Traefik's forward auth can reach it."""
    app = create_app(settings, sessions=session_factory, redactor=redactor)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="on"))
    serving = asyncio.create_task(server.serve(sockets=[listening]))
    async with asyncio.timeout(10):
        while not server.started:  # noqa: ASYNC110  (uvicorn offers no event to wait on)
            await asyncio.sleep(0.01)
    port = listening.getsockname()[1]
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            yield client
    finally:
        server.should_exit = True
        await serving
        listening.close()


async def running_preview(deps: PreviewDeps, ticket_id: int) -> Preview:
    """Run the preview loop until the ticket's preview is running."""
    deadline = time.monotonic() + deps.settings.preview_start_timeout_s
    while time.monotonic() < deadline:
        await preview_step(deps)
        async with deps.sessions() as session:
            preview = await session.scalar(select(Preview).where(Preview.ticket_id == ticket_id))
        assert preview is not None
        if preview.status is PreviewStatus.RUNNING:
            return preview
        assert preview.status is PreviewStatus.STARTING, preview.error
        await asyncio.sleep(2)
    pytest.fail("the preview wasn't ready in time")


async def through_traefik(
    host: str, path: str, cookies: dict[str, str] | None = None
) -> httpx.Response:
    """A request to the preview's address through Traefik. Traefik picks up a new
    container from Docker's events within moments, so a 404 is retried briefly."""
    async with httpx.AsyncClient(base_url=TRAEFIK, timeout=30, cookies=cookies) as client:
        response = await client.get(path, headers={"Host": host})
        for _ in range(50):
            if response.status_code != 404:
                break
            await asyncio.sleep(0.2)
            response = await client.get(path, headers={"Host": host})
    return response


async def test_a_signed_in_visitor_reaches_the_preview_signed_in_to_a_seeded_account(
    traefik: str,
    api: httpx.AsyncClient,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    workspaces: Path,
) -> None:
    async with session_factory() as session, session.begin():
        ticket = await walk(session, await new_ticket(session), TO_PREVIEW_READY)
    await standin_working_copy(ticket.id, workspaces)
    deps = PreviewDeps(session_factory, DockerPreviewBackend(), Settings())
    preview = await running_preview(deps, ticket.id)
    assert preview.container is not None
    visible = f"{preview.address}:{TRAEFIK_PORT}"  # the Host header a browser sends
    try:
        # Without a pass, Traefik's forward auth sends the visitor to the portal.
        refused = await through_traefik(visible, "/")
        assert refused.status_code == 302
        assert refused.headers["location"] == f"{PORTAL}/tickets/{ticket.id}"

        # Signed in to the portal, the preview link leads in.
        now = int(time.time())
        signed_in = await api.post(
            "/auth/token",
            data={"token": sign(sub="requester-1", iat=now, exp=now + 300), "next": "/"},
        )
        assert signed_in.status_code == 303
        link = await api.get(f"/api/tickets/{ticket.id}/preview/open")
        assert link.status_code == 303
        target = urlsplit(link.headers["location"])
        assert target.hostname == preview.address

        swapped = await through_traefik(visible, f"{target.path}?{target.query}")
        assert swapped.status_code == 302, swapped.text
        assert target.netloc == visible
        assert swapped.headers["location"] == f"http://{visible}{LOGIN_PATH}"
        cookie = swapped.cookies[COOKIE_NAME]

        # The preview's own login route signs the visitor in to a seeded account.
        login = await through_traefik(visible, LOGIN_PATH, {COOKIE_NAME: cookie})
        assert login.status_code in (302, 303, 307), login.text
        session_cookies = {k: v for k, v in login.cookies.items() if "session-token" in k}
        assert session_cookies, login.headers

        home = await through_traefik(visible, "/", {COOKIE_NAME: cookie, **session_cookies})
        assert home.status_code == 200
        assert "Upcoming events" in home.text or "No upcoming events" in home.text

        # The preview's session alone doesn't get past the login check.
        alone = await through_traefik(visible, "/", session_cookies)
        assert alone.status_code == 302
    finally:
        await stop_preview(preview.container)
