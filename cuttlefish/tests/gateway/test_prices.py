from decimal import Decimal

import pytest

from cuttlefish.gateway import PRICES, TokenUsage, UnknownModel, price_of

OPUS = price_of("claude-opus-5-5")


def test_cost_adds_every_kind_of_token() -> None:
    usage = TokenUsage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
    )
    # $4 input + $20 output + $0.20 cache read + $5 cache write
    assert OPUS.cost(usage) == Decimal("29.20")


def test_cost_rounds_up_to_the_database_precision() -> None:
    # One input token costs $0.000004; one output token $0.00002. A third of a
    # millionth of a dollar still counts as a whole one.
    assert OPUS.cost(TokenUsage(input_tokens=1, output_tokens=0)) == Decimal("0.000004")
    assert price_of("claude-sonnet-5-5").cost(
        TokenUsage(input_tokens=0, output_tokens=0, cache_read_tokens=3)
    ) == Decimal("0.000001")


def test_worst_case_prices_input_as_a_cache_write_and_every_output_token() -> None:
    # 1000 input tokens at $5/M (cache write) + 2000 output tokens at $20/M
    assert OPUS.worst_case(1000, 2000) == Decimal("0.045")


def test_worst_case_is_never_less_than_any_actual_cost() -> None:
    for price in PRICES.values():
        worst = price.worst_case(500, 300)
        for usage in (
            TokenUsage(input_tokens=500, output_tokens=300),
            TokenUsage(input_tokens=0, output_tokens=300, cache_write_tokens=500),
            TokenUsage(input_tokens=0, output_tokens=300, cache_read_tokens=500),
        ):
            assert price.cost(usage) <= worst


def test_an_unknown_model_has_no_price() -> None:
    with pytest.raises(UnknownModel, match="claude-opus-5-5"):
        price_of("claude-mystery-1")
