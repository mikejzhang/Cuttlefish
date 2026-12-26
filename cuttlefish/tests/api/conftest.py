"""Fixtures for API tests: the app over the test database, a fixed clock, and sign-in.

The app is driven in process through httpx, over `https://` so the session cookie's
`Secure` flag is exercised as in production.
"""

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api import create_app
from cuttlefish.api.redaction import Redactor
from cuttlefish.config import Settings
from tests.api.tokens import KEY, NOW, sign

OWNER_ID = "owner-1"
BASE_URL = "https://cuttlefish.test"


class Clock:
    """A clock the test can move."""

    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock(NOW)


@pytest.fixture(scope="session")
def redactor() -> Redactor:
    """The real redactor, loaded once: spaCy's model takes a moment to load."""
    return Redactor()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        identity_key=SecretStr(KEY),
        session_secret=SecretStr("test-session-secret-at-least-32-bytes"),
        owner_id=OWNER_ID,
    )


@pytest_asyncio.fixture
async def client(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    redactor: Redactor,
    clock: Clock,
) -> AsyncIterator[AsyncClient]:
    app = create_app(settings, sessions=session_factory, redactor=redactor, clock=clock)
    # httpx doesn't run the lifespan, which starts the live-update listener.
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client,
    ):
        yield client


async def sign_in(
    client: AsyncClient, token: str | None = None, next_path: str = "/", **claims: str
) -> Response:
    """Post a token to `/auth/token` as the button does; signs one from `claims` if not given."""
    form = {"token": token if token is not None else sign(**claims), "next": next_path}
    return await client.post("/auth/token", data=form)


@pytest_asyncio.fixture
async def requester(client: AsyncClient) -> AsyncClient:
    """`client`, signed in as a requester."""
    response = await sign_in(client, sub="requester-1", name="Rita Requester")
    assert response.status_code == 303
    return client


@pytest_asyncio.fixture
async def owner(client: AsyncClient) -> AsyncClient:
    """`client`, signed in as the owner."""
    response = await sign_in(client, sub=OWNER_ID, name="Olive Owner")
    assert response.status_code == 303
    return client
