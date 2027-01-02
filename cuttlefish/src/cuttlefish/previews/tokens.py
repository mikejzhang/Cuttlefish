"""The passes that let a signed-in visitor into one preview (ARCHITECTURE.md 6, spec 7.6).

A preview's address is not under the portal's, so the portal's session cookie never
reaches it. Instead:

1. The portal's preview link goes to the API, which, given a portal session, signs a
   **link pass** for that one preview, valid for a minute, and redirects to the
   preview's `AUTH_PATH` with it.
2. Traefik asks the API about every preview request (forward auth). On `AUTH_PATH` with
   a valid link pass, the API answers with a redirect to the preview's login route and
   a **cookie pass** for that preview's address only.
3. Every later request carries the cookie pass, which the API checks the same way, with
   the preview still running.

Both passes are JSON Web Tokens signed with a key derived from the session secret, each
with its own audience so one can't stand in for the other.
"""

import hashlib
import hmac
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import jwt

ALGORITHM = "HS256"
COOKIE_NAME = "cuttlefish_preview"
AUTH_PATH = "/.cuttlefish/auth"  # handled by forward auth; the app never sees it
LOGIN_PATH = "/cuttlefish/preview-login"  # the app's own (target app contract, section 3)
CLOCK_SKEW_S = 30
REQUIRED_CLAIMS = ("aud", "sub", "ticket", "preview", "host", "iat", "exp")


class PassKind(StrEnum):
    LINK = "cuttlefish-preview-link"
    COOKIE = "cuttlefish-preview-cookie"


@dataclass(frozen=True)
class PreviewPass:
    ticket_id: int
    preview_id: int
    host: str  # the preview's address
    user_id: int  # who it was given to
    expires: float  # seconds since the epoch


class InvalidPass(Exception):  # noqa: N818  (reads better at the raise site)
    """The pass is not valid. The message says why."""


def pass_key(session_secret: str) -> bytes:
    """A key for preview passes only, derived from the session secret."""
    return hmac.new(session_secret.encode(), b"cuttlefish preview passes", hashlib.sha256).digest()


def sign_pass(grant: PreviewPass, kind: PassKind, key: bytes, now: float) -> str:
    claims = {
        "aud": kind.value,
        "sub": str(grant.user_id),
        "ticket": grant.ticket_id,
        "preview": grant.preview_id,
        "host": grant.host,
        "iat": int(now),
        "exp": int(grant.expires),
    }
    return jwt.encode(claims, key, algorithm=ALGORITHM)


def verify_pass(token: str, kind: PassKind, key: bytes, now: float) -> PreviewPass:
    try:
        claims: dict[str, Any] = jwt.decode(  # pyright: ignore[reportUnknownMemberType]
            token,
            key,
            algorithms=[ALGORITHM],
            audience=kind.value,
            options={
                "require": list(REQUIRED_CLAIMS),
                # Checked below against `now`, so tests can move the clock.
                "verify_exp": False,
                "verify_iat": False,
                "verify_nbf": False,
            },
        )
    except jwt.InvalidTokenError as error:
        raise InvalidPass(str(error) or type(error).__name__) from None
    ticket, preview, exp = claims["ticket"], claims["preview"], claims["exp"]
    host, sub = claims["host"], claims["sub"]
    if not all(
        isinstance(value, int) and not isinstance(value, bool) for value in (ticket, preview, exp)
    ):
        raise InvalidPass("The pass's ticket, preview and expiry must be whole numbers")
    if not isinstance(host, str) or not isinstance(sub, str) or not sub.isdigit():
        raise InvalidPass("The pass's host and user are malformed")
    if now > exp + CLOCK_SKEW_S:
        raise InvalidPass("The pass has expired")
    return PreviewPass(
        ticket_id=ticket, preview_id=preview, host=host, user_id=int(sub), expires=exp
    )
