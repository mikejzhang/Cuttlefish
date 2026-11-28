"""Identity tokens signed by the target app (target app contract, section 4.3).

The target app signs a short-lived JSON Web Token naming the signed-in user, with a
key it shares with Cuttlefish. `verify_identity_token()` accepts it only if every
rule in the contract holds:

    identity = verify_identity_token(token, key, now=time.time())  # raises InvalidToken

The clock is passed in, so tests can check the contract's test vector at a fixed time.
"""

from dataclasses import dataclass
from typing import Any

import jwt

AUDIENCE = "cuttlefish"
ALGORITHM = "HS256"
MAX_LIFETIME_S = 300
CLOCK_SKEW_S = 30
MIN_KEY_BYTES = 32
REQUIRED_CLAIMS = ("aud", "sub", "name", "email", "iat", "exp")


@dataclass(frozen=True)
class Identity:
    external_id: str  # the user's ID in the target app (`sub`)
    name: str
    email: str


class InvalidToken(Exception):  # noqa: N818  (reads better at the raise site)
    """The token breaks a rule in contract section 4.3. The message says which."""


def verify_identity_token(token: str, key: bytes, now: float) -> Identity:
    """Check `token` against the contract and return who it names."""
    try:
        claims: dict[str, Any] = jwt.decode(  # pyright: ignore[reportUnknownMemberType]
            token,
            key,
            algorithms=[ALGORITHM],  # any other algorithm, `none` included, is refused
            audience=AUDIENCE,
            options={
                "require": list(REQUIRED_CLAIMS),
                # Times are checked below, against `now` rather than the system clock.
                "verify_exp": False,
                "verify_iat": False,
                "verify_nbf": False,
            },
        )
    except jwt.InvalidTokenError as error:
        raise InvalidToken(str(error) or type(error).__name__) from None

    iat, exp = _seconds(claims, "iat"), _seconds(claims, "exp")
    if exp < iat:
        raise InvalidToken("The token expires before it was issued")
    if exp - iat > MAX_LIFETIME_S:
        raise InvalidToken(f"The token's lifetime is over {MAX_LIFETIME_S} seconds")
    if now > exp + CLOCK_SKEW_S:
        raise InvalidToken("The token has expired")
    # Not in the contract's list, but without it a token issued in the future would
    # stay valid until long after it was made, defeating the 300-second lifetime.
    if iat > now + CLOCK_SKEW_S:
        raise InvalidToken("The token was issued in the future")

    return Identity(
        external_id=_text(claims, "sub"),
        name=_text(claims, "name"),
        email=_text(claims, "email"),
    )


def _seconds(claims: dict[str, Any], name: str) -> float:
    value = claims[name]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise InvalidToken(f"The {name!r} claim must be a number of seconds")
    return float(value)


def _text(claims: dict[str, Any], name: str) -> str:
    value = claims[name]
    if not isinstance(value, str) or not value.strip():
        raise InvalidToken(f"The {name!r} claim must be non-empty text")
    return value
