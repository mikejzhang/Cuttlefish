"""Identity tokens for tests: well-formed ones, and the broken ones contract 4.3 refuses."""

import base64
import hashlib
import hmac
import json
import warnings
from dataclasses import dataclass
from typing import Any

import jwt

# From the target app contract, section 4.3.
KEY = "cuttlefish-contract-test-vector-key-0001"
TEST_VECTOR = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJhdWQiOiJjdXR0bGVmaXNoIiwic3ViIjoidXNlci0xIiwibmFtZSI6IkFkYSBMb3ZlbGFjZSIsImVtYWlsIjoiYWRh"
    "QGV4YW1wbGUuY29tIiwiaWF0IjoxNzk1MDAwMDAwLCJleHAiOjE3OTUwMDAzMDB9."
    "TC8JpnsFItja_LlQP7vDw_v2Qk9-tjDsCwyoEO99isU"
)
VECTOR_IAT = 1795000000
NOW = VECTOR_IAT + 100  # inside the test vector's lifetime


def claims(**overrides: object) -> dict[str, Any]:
    """Valid claims issued at `NOW`, with any of them replaced."""
    base: dict[str, Any] = {
        "aud": "cuttlefish",
        "sub": "user-1",
        "name": "Ada Lovelace",
        "email": "ada@example.com",
        "iat": NOW,
        "exp": NOW + 300,
    }
    base.update(overrides)
    return base


def sign(*, key: str = KEY, algorithm: str = "HS256", **overrides: object) -> str:
    with warnings.catch_warnings():
        # The contract's key is shorter than PyJWT recommends for HS512. Only the
        # wrong-algorithm test signs with HS512, and its token must be refused anyway.
        warnings.simplefilter("ignore", jwt.warnings.InsecureKeyLengthWarning)
        return jwt.encode(claims(**overrides), key.encode(), algorithm=algorithm)  # pyright: ignore[reportUnknownMemberType]


def without(claim: str) -> str:
    payload = claims()
    del payload[claim]
    return jwt.encode(payload, KEY.encode(), algorithm="HS256")  # pyright: ignore[reportUnknownMemberType]


def forge(header: dict[str, Any], *, signed: bool = True) -> str:
    """A token with any header, HMAC-signed with the right key (or unsigned).

    PyJWT won't sign with a mismatched header, so this builds one by hand: the way an
    attacker would try to switch algorithms.
    """
    parts = [_b64(json.dumps(header).encode()), _b64(json.dumps(claims()).encode())]
    signing_input = ".".join(parts).encode()
    signature = hmac.new(KEY.encode(), signing_input, hashlib.sha256).digest() if signed else b""
    return ".".join([*parts, _b64(signature)])


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


@dataclass(frozen=True)
class Refusal:
    """A token contract 4.3 says Cuttlefish must refuse, and why."""

    id: str
    token: str


REFUSALS = [
    Refusal("algorithm HS512", sign(algorithm="HS512")),
    Refusal("algorithm none", forge({"alg": "none", "typ": "JWT"}, signed=False)),
    Refusal("algorithm RS256 in the header", forge({"alg": "RS256", "typ": "JWT"})),
    Refusal("wrong signature", sign(key="a-different-key-that-is-at-least-32-bytes")),
    Refusal("tampered claims", sign()[:-4] + "AAAA"),
    Refusal("wrong audience", sign(aud="someone-else")),
    *(Refusal(f"missing {claim}", without(claim)) for claim in claims()),
    Refusal("lifetime over 300 seconds", sign(exp=NOW + 301)),
    Refusal("expired beyond the clock skew", sign(iat=NOW - 400, exp=NOW - 31)),
    Refusal("issued in the future", sign(iat=NOW + 31, exp=NOW + 331)),
    Refusal("expires before it was issued", sign(exp=NOW - 1)),
    Refusal("iat is not a number", sign(iat="soon")),
    Refusal("sub is not text", sign(sub=42)),
    Refusal("empty name", sign(name=" ")),
    Refusal("not a token", "not-a-token"),
    Refusal("empty", ""),
]
