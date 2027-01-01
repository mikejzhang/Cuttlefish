"""Signing in as the GitHub App: the JWT, the installation token and its cache (4.7)."""

import asyncio

import jwt
import pytest

from cuttlefish.config import Settings
from cuttlefish.github.app import GitHubApp, GitHubError, app_for
from tests.github.fakes import APP_ID, TOKEN_LIFETIME_S, FakeGitHub


async def test_the_app_swaps_a_signed_jwt_for_an_installation_token(
    github_app: GitHubApp, fake_github: FakeGitHub
) -> None:
    token = await github_app.token()

    assert token == "ghs_fake1"  # noqa: S105  (the fake's)
    [installation, exchange] = fake_github.requests
    assert installation.url.path.endswith("/installation")
    assert exchange.url.path.endswith("/access_tokens")
    claims = jwt.decode(  # pyright: ignore[reportUnknownMemberType]
        github_app.app_jwt(), options={"verify_signature": False}
    )
    assert claims["iss"] == APP_ID
    assert claims["exp"] - claims["iat"] <= 600


async def test_the_token_is_reused_until_shortly_before_it_expires(
    github_app: GitHubApp, fake_github: FakeGitHub
) -> None:
    first = await github_app.token()
    fake_github.clock.now += TOKEN_LIFETIME_S - 6 * 60  # 6 minutes left: still used
    assert await github_app.token() == first
    fake_github.clock.now += 2 * 60  # 4 minutes left: swapped for a new one
    second = await github_app.token()

    assert second != first
    assert fake_github.tokens_issued == 2
    installation_lookups = [r for r in fake_github.requests if r.url.path.endswith("/installation")]
    assert len(installation_lookups) == 1  # the installation is looked up once


async def test_concurrent_callers_share_one_exchange(
    github_app: GitHubApp, fake_github: FakeGitHub
) -> None:
    tokens = await asyncio.gather(*(github_app.token() for _ in range(10)))

    assert set(tokens) == {"ghs_fake1"}
    assert fake_github.tokens_issued == 1


async def test_api_calls_use_the_installation_token_never_in_the_url(
    github_app: GitHubApp, fake_github: FakeGitHub
) -> None:
    assert await github_app.default_branch() == "main"

    call = fake_github.requests[-1]
    assert call.headers["Authorization"] == "Bearer ghs_fake1"
    assert all("ghs_" not in str(request.url) for request in fake_github.requests)


async def test_an_error_status_raises_with_githubs_message(
    github_app: GitHubApp, fake_github: FakeGitHub
) -> None:
    fake_github.fail_with = 403

    with pytest.raises(GitHubError, match="403: failing on purpose") as raised:
        await github_app.token()
    assert raised.value.status_code == 403


async def test_app_for_returns_the_registered_app(
    settings: Settings, github_app: GitHubApp
) -> None:
    assert app_for(settings) is github_app


def test_the_app_needs_its_id_key_and_repository() -> None:
    with pytest.raises(ValueError, match="CUTTLEFISH_GITHUB_APP_ID"):
        GitHubApp(Settings())
