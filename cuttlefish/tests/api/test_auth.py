"""Sign-in through `POST /auth/token`, sessions and `GET /api/me`."""

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api import ConfigError, create_app
from cuttlefish.api.app import SESSION_COOKIE
from cuttlefish.api.routes.auth import safe_next
from cuttlefish.config import Settings
from cuttlefish.db.models import User, UserRole
from tests.api.conftest import OWNER_ID, Clock, sign_in
from tests.api.tokens import REFUSALS, TEST_VECTOR, VECTOR_IAT, Refusal


async def _users(session_factory: async_sessionmaker[AsyncSession]) -> list[User]:
    async with session_factory() as session:
        return list(await session.scalars(select(User).order_by(User.id)))


async def test_sign_in_with_the_test_vector_creates_the_user_and_a_session(
    client: AsyncClient, clock: Clock, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    clock.now = VECTOR_IAT + 1
    response = await sign_in(client, TEST_VECTOR, next_path="/new?page_url=%2Ftasks%2F12")

    assert response.status_code == 303
    assert response.headers["location"] == "/new?page_url=%2Ftasks%2F12"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    assert "httponly" in cookie.lower()
    assert "secure" in cookie.lower()
    assert "samesite=lax" in cookie.lower()

    [user] = await _users(session_factory)
    assert (user.external_id, user.name, user.email) == (
        "user-1",
        "Ada Lovelace",
        "ada@example.com",
    )
    assert user.role is UserRole.REQUESTER

    me = await client.get("/api/me")
    assert me.status_code == 200
    assert me.json() == {
        "id": user.id,
        "name": "Ada Lovelace",
        "email": "ada@example.com",
        "role": "requester",
    }


async def test_signing_in_again_updates_the_user(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(client, sub="user-1", name="Ada", email="ada@old.example.com")
    await sign_in(client, sub="user-1", name="Ada Lovelace", email="ada@example.com")

    [user] = await _users(session_factory)
    assert (user.name, user.email) == ("Ada Lovelace", "ada@example.com")


async def test_the_owner_is_the_user_named_in_the_settings(client: AsyncClient) -> None:
    await sign_in(client, sub=OWNER_ID)
    me = await client.get("/api/me")
    assert me.json()["role"] == "owner"


async def test_the_role_follows_the_owner_setting_at_each_sign_in(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    client: AsyncClient,
    clock: Clock,
) -> None:
    await sign_in(client, sub=OWNER_ID)
    settings.owner_id = "someone-else"
    await sign_in(client, sub=OWNER_ID)
    [user] = await _users(session_factory)
    assert user.role is UserRole.REQUESTER


@pytest.mark.parametrize("refusal", REFUSALS, ids=lambda refusal: refusal.id)
async def test_a_refused_token_gets_401_and_no_session(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession], refusal: Refusal
) -> None:
    response = await sign_in(client, refusal.token)

    assert response.status_code == 401
    assert "Sign-in failed" in response.text
    assert "set-cookie" not in response.headers
    assert await _users(session_factory) == []
    assert (await client.get("/api/me")).status_code == 401


async def test_a_new_sign_in_replaces_the_session(client: AsyncClient) -> None:
    await sign_in(client, sub="user-1")
    await sign_in(client, sub="user-2", name="Grace Hopper")
    assert (await client.get("/api/me")).json()["name"] == "Grace Hopper"


async def test_me_without_a_session_is_401(client: AsyncClient) -> None:
    assert (await client.get("/api/me")).status_code == 401


async def test_a_tampered_session_cookie_is_ignored(client: AsyncClient) -> None:
    await sign_in(client, sub="user-1")
    client.cookies.set(SESSION_COOKIE, "eyJ1c2VyX2lkIjogMX0=.forged.signature")
    assert (await client.get("/api/me")).status_code == 401


async def test_a_session_for_a_deleted_user_is_401(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(client, sub="user-1")
    async with session_factory() as session, session.begin():
        for user in await session.scalars(select(User)):
            await session.delete(user)
    assert (await client.get("/api/me")).status_code == 401


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/", "/"),
        ("/tickets/3", "/tickets/3"),
        (
            "/new?page_url=https%3A%2F%2Fapp.example.org%2Ftasks",
            "/new?page_url=https%3A%2F%2Fapp.example.org%2Ftasks",
        ),
        ("", "/"),
        ("tickets/3", "/"),
        ("https://evil.example.com/", "/"),
        ("//evil.example.com/", "/"),
        ("/\\evil.example.com/", "/"),
        ("/\tevil", "/"),
        ("javascript:alert(1)", "/"),
    ],
)
def test_next_must_be_a_path_on_this_site(value: str, expected: str) -> None:
    assert safe_next(value) == expected


async def test_an_unsafe_next_redirects_home(client: AsyncClient) -> None:
    response = await sign_in(client, next_path="https://evil.example.com/")
    assert response.headers["location"] == "/"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"identity_key": None}, "CUTTLEFISH_IDENTITY_KEY"),
        ({"identity_key": SecretStr("too-short")}, "at least 32 bytes"),
        ({"session_secret": None}, "CUTTLEFISH_SESSION_SECRET"),
        ({"session_secret": SecretStr("too-short")}, "at least 32 bytes"),
    ],
)
def test_the_app_refuses_to_start_without_its_secrets(
    settings: Settings, changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        create_app(settings.model_copy(update=changes))
