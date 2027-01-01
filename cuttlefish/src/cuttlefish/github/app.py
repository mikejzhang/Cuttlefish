"""Signing in as the GitHub App (ADR-0010, task 4.7).

GitHub's App flow has two steps:

1. A short-lived JSON Web Token, signed with the App's private key (RS256), proves the
   caller is the App. It can only manage the App itself.
2. The App swaps it for an **installation token**, which acts on the repositories the
   App is installed on, with only the App's permissions, for an hour.

The installation token is kept in memory until 5 minutes before it expires, so each
call doesn't swap again, and a lock makes concurrent callers share one swap. It is
never logged, put in a URL or written to disk.

    app = app_for(settings)                  # one per process and App
    branch = await app.default_branch()
    response = await app.request("GET", f"/repos/{app.repository}/pulls")

Tests give the App an httpx client with a mock transport (`tests/github/fakes.py`) and
register it with `register_app()`, so code that calls `app_for()` uses it.
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
import jwt

from cuttlefish.config import Settings

__all__ = [
    "GitHubApp",
    "GitHubError",
    "app_for",
    "forget_app",
    "register_app",
]

API_VERSION = "2022-11-28"
JWT_BACKDATE_S = 60  # GitHub allows for clock drift this way
JWT_LIFETIME_S = 9 * 60  # GitHub's limit is 10 minutes
TOKEN_MARGIN_S = 5 * 60  # swap for a new installation token this long before expiry
TIMEOUT_S = 30.0


class GitHubError(Exception):
    """A GitHub API call failed."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class _Token:
    value: str
    expires_at: float  # seconds since the epoch


class GitHubApp:
    """The GitHub App, signed in to its installation on the target app's repository."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        app_id, key = settings.github_app_id, settings.github_app_private_key
        repository = settings.github_repository
        if not (app_id and key and repository):
            raise ValueError(
                "Set CUTTLEFISH_GITHUB_APP_ID, CUTTLEFISH_GITHUB_APP_PRIVATE_KEY "
                "and CUTTLEFISH_GITHUB_REPOSITORY"
            )
        self.settings = settings
        self.repository = repository
        self._app_id = app_id
        self._private_key = key.get_secret_value()
        self._client = client or httpx.AsyncClient(timeout=TIMEOUT_S)
        self._base = settings.github_api_url.rstrip("/")
        self._clock = clock
        self._token: _Token | None = None
        self._installation_id: int | None = None
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        await self._client.aclose()

    def app_jwt(self) -> str:
        """A JSON Web Token that proves the caller is the App, valid for 9 minutes."""
        now = int(self._clock())
        claims = {"iat": now - JWT_BACKDATE_S, "exp": now + JWT_LIFETIME_S, "iss": self._app_id}
        return jwt.encode(claims, self._private_key, algorithm="RS256")  # pyright: ignore[reportUnknownMemberType]

    async def token(self) -> str:
        """An installation token with at least 5 minutes left, swapped for only when
        the cached one is missing or close to expiry."""
        async with self._lock:
            token = self._token
            if token is None or token.expires_at - self._clock() < TOKEN_MARGIN_S:
                token = self._token = await self._exchange()
            return token.value

    async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Call the REST API as the installation. Raises `GitHubError` on an error status."""
        headers = {"Authorization": f"Bearer {await self.token()}"}
        return await self._send(method, path, headers, **kwargs)

    async def json(self, method: str, path: str, **kwargs: Any) -> Any:
        return (await self.request(method, path, **kwargs)).json()

    async def default_branch(self) -> str:
        repository = await self.json("GET", f"/repos/{self.repository}")
        branch = repository.get("default_branch")
        if not isinstance(branch, str) or not branch:
            raise GitHubError(f"{self.repository} has no default branch")
        return branch

    async def _exchange(self) -> _Token:
        app_auth = {"Authorization": f"Bearer {self.app_jwt()}"}
        if self._installation_id is None:
            installation = await self._send(
                "GET", f"/repos/{self.repository}/installation", app_auth
            )
            self._installation_id = int(installation.json()["id"])
        response = await self._send(
            "POST", f"/app/installations/{self._installation_id}/access_tokens", app_auth
        )
        body = response.json()
        expires = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
        return _Token(value=body["token"], expires_at=expires.timestamp())

    async def _send(
        self, method: str, path: str, headers: dict[str, str], **kwargs: Any
    ) -> httpx.Response:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "cuttlefish",
            **headers,
        }
        try:
            response = await self._client.request(
                method, f"{self._base}{path}", headers=headers, **kwargs
            )
        except httpx.HTTPError as error:
            raise GitHubError(f"{method} {path} failed: {type(error).__name__}") from error
        if response.is_error:
            message = _error_message(response)
            raise GitHubError(
                f"{method} {path} returned {response.status_code}: {message}",
                response.status_code,
            )
        return response


def _error_message(response: httpx.Response) -> str:
    try:
        return str(response.json().get("message", ""))[:500]
    except ValueError:
        return response.text[:500]


type _Key = tuple[str, str, str]
_apps: dict[_Key, GitHubApp] = {}


def _key(settings: Settings) -> _Key:
    return (settings.github_api_url, settings.github_app_id or "", settings.github_repository or "")


def app_for(settings: Settings) -> GitHubApp:
    """This process's App for these settings, made on first use, so every caller shares
    one cached installation token."""
    key = _key(settings)
    app = _apps.get(key)
    if app is None:
        app = _apps[key] = GitHubApp(settings)
    return app


def register_app(app: GitHubApp) -> None:
    """Make `app_for()` return `app` for its settings (tests, and the API's lifespan)."""
    _apps[_key(app.settings)] = app


def forget_app(app: GitHubApp) -> None:
    if _apps.get(_key(app.settings)) is app:
        del _apps[_key(app.settings)]
