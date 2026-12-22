"""`verify_identity_token()` against target app contract section 4.3. No database needed."""

import pytest

from cuttlefish.api.identity import Identity, InvalidToken, verify_identity_token
from tests.api.tokens import KEY, NOW, REFUSALS, TEST_VECTOR, VECTOR_IAT, Refusal, sign


def test_accepts_the_contract_test_vector() -> None:
    identity = verify_identity_token(TEST_VECTOR, KEY.encode(), now=VECTOR_IAT + 1)
    assert identity == Identity("user-1", "Ada Lovelace", "ada@example.com")


def test_accepts_a_token_within_the_clock_skew_after_expiry() -> None:
    token = sign(iat=NOW - 300, exp=NOW - 30)
    assert verify_identity_token(token, KEY.encode(), now=NOW).external_id == "user-1"


def test_accepts_a_token_issued_just_ahead_of_our_clock() -> None:
    token = sign(iat=NOW + 30, exp=NOW + 330)
    assert verify_identity_token(token, KEY.encode(), now=NOW).external_id == "user-1"


def test_accepts_a_lifetime_of_exactly_300_seconds() -> None:
    assert verify_identity_token(sign(exp=NOW + 300), KEY.encode(), now=NOW).name == "Ada Lovelace"


def test_refuses_the_test_vector_once_it_has_expired() -> None:
    with pytest.raises(InvalidToken, match="expired"):
        verify_identity_token(TEST_VECTOR, KEY.encode(), now=VECTOR_IAT + 300 + 31)


@pytest.mark.parametrize("refusal", REFUSALS, ids=lambda refusal: refusal.id)
def test_refuses(refusal: Refusal) -> None:
    with pytest.raises(InvalidToken):
        verify_identity_token(refusal.token, KEY.encode(), now=NOW)
