"""A fake GitHub for tests: the REST API through httpx's mock transport, and a local
bare repository standing in for the repository on github.com.

    fake = FakeGitHub(repository="owner/app", private_key=KEY)
    app = GitHubApp(settings, client=fake.client(), clock=fake.clock)

It checks what the real GitHub checks for the calls Cuttlefish makes: a JWT signed
with the App's key to get an installation token, and a current installation token for
everything else. It issues tokens that expire and counts how many it issued. Other
packages' tests may import it.
"""

import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

APP_ID = "12345"
INSTALLATION_ID = 678
TOKEN_LIFETIME_S = 3600
API_URL = "https://api.github.test"


def make_private_key() -> str:
    """An RSA private key in PEM, for the App. Slow-ish: make one per test session."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def run_git(repo: Path, *args: str) -> str:
    options = ["-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"]
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
    return subprocess.run(  # noqa: S603  (fixed git commands in tests)
        ["git", *options, *identity, *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def make_remote(folder: Path, files: dict[str, str], *, branch: str = "main") -> tuple[Path, str]:
    """A bare repository with one commit of `files` on `branch`, standing in for the
    repository on GitHub. Returns its path and the commit."""
    seed = folder / "seed"
    seed.mkdir(parents=True)
    run_git(seed, "init", "--quiet", "-b", branch)
    write_files(seed, files)
    run_git(seed, "add", ".")
    run_git(seed, "commit", "--quiet", "-m", "Initial")
    remote = folder / "remote.git"
    run_git(folder, "clone", "--quiet", "--bare", str(seed), str(remote))
    return remote, run_git(seed, "rev-parse", "HEAD")


def push_commit(remote: Path, scratch: Path, files: dict[str, str], *, branch: str = "main") -> str:
    """Add a commit to `branch` of the bare `remote`, as someone merging upstream would.
    Returns the new commit."""
    scratch.mkdir(parents=True, exist_ok=True)
    clone = scratch / f"clone-{time.monotonic_ns()}"
    run_git(scratch, "clone", "--quiet", "-b", branch, str(remote), str(clone))
    write_files(clone, files)
    run_git(clone, "add", ".")
    run_git(clone, "commit", "--quiet", "-m", "Upstream change")
    run_git(clone, "push", "--quiet", "origin", branch)
    return run_git(clone, "rev-parse", "HEAD")


def write_files(root: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


@dataclass
class FakeClock:
    now: float = field(default_factory=time.time)

    def __call__(self) -> float:
        return self.now


@dataclass
class FakeGitHub:
    """The REST API of one repository with the App installed on it."""

    repository: str
    private_key: str
    default_branch: str = "main"
    clock: FakeClock = field(default_factory=FakeClock)
    tokens: dict[str, float] = field(default_factory=dict[str, float])  # token: expiry
    requests: list[httpx.Request] = field(default_factory=list[httpx.Request])
    # Fail every call with this status, for error handling tests.
    fail_with: int | None = None

    @property
    def tokens_issued(self) -> int:
        return len(self.tokens)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_with is not None:
            return _error(self.fail_with, "failing on purpose")
        method, path = request.method, request.url.path
        if (method, path) == ("GET", f"/repos/{self.repository}/installation"):
            return self._as_app(request) or httpx.Response(200, json={"id": INSTALLATION_ID})
        if (method, path) == ("POST", f"/app/installations/{INSTALLATION_ID}/access_tokens"):
            return self._as_app(request) or self._issue_token()
        refused = self._as_installation(request)
        if refused is not None:
            return refused
        if (method, path) == ("GET", f"/repos/{self.repository}"):
            return httpx.Response(
                200, json={"full_name": self.repository, "default_branch": self.default_branch}
            )
        return _error(404, "Not Found")

    def _issue_token(self) -> httpx.Response:
        token = f"ghs_fake{len(self.tokens) + 1}"
        expires = self.clock() + TOKEN_LIFETIME_S
        self.tokens[token] = expires
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(expires))
        return httpx.Response(201, json={"token": token, "expires_at": stamp})

    def _as_app(self, request: httpx.Request) -> httpx.Response | None:
        """None if the request carries a valid App JWT, else the refusal."""
        bearer = _bearer(request)
        if bearer is None:
            return _error(401, "Requires authentication")
        public = serialization.load_pem_private_key(self.private_key.encode(), None).public_key()
        try:
            claims: dict[str, Any] = jwt.decode(  # pyright: ignore[reportUnknownMemberType]
                bearer,
                public,  # pyright: ignore[reportArgumentType]
                algorithms=["RS256"],
                options={"verify_exp": False, "verify_iat": False},
            )
        except jwt.InvalidTokenError:
            return _error(401, "A JSON web token could not be decoded")
        if claims.get("iss") != APP_ID or not claims["iat"] <= self.clock() < claims["exp"]:
            return _error(401, "'Expiration time' claim ('exp') is invalid")
        if claims["exp"] - claims["iat"] > 600:
            return _error(401, "JWT lifetime is too long")
        return None

    def _as_installation(self, request: httpx.Request) -> httpx.Response | None:
        bearer = _bearer(request)
        if bearer is None or self.tokens.get(bearer, 0) <= self.clock():
            return _error(401, "Bad credentials")
        return None


def _bearer(request: httpx.Request) -> str | None:
    match = re.fullmatch(r"Bearer (\S+)", request.headers.get("Authorization", ""))
    return match.group(1) if match else None


def _error(status: int, message: str) -> httpx.Response:
    return httpx.Response(status, content=json.dumps({"message": message}).encode())
