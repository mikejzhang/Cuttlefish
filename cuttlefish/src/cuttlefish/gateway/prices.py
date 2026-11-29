"""What each model costs, for the budget check and the spend record (spec 13.3).

Prices are US dollars per million tokens, from Anthropic's price list (November 2026).
A model that isn't listed can't be used: the gateway refuses it, so a call can never
skip the budget check because its price is unknown. Fake models are priced like the
model they stand in for, so tests exercise the same arithmetic.

Costs are rounded **up** to the database's six decimal places, so recorded spend never
understates what was charged.
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

__all__ = ["PRICES", "ModelPrice", "TokenUsage", "UnknownModel", "price_of"]

_MILLION = Decimal(1_000_000)
_CENTS_OF_A_CENT = Decimal("0.000001")  # Numeric(12, 6), as in db/models.py


@dataclass(frozen=True)
class TokenUsage:
    """The tokens one call used, as the API reports them."""

    input_tokens: int  # not read from or written to the cache
    output_tokens: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True)
class ModelPrice:
    """Dollars per million tokens."""

    input: Decimal
    output: Decimal
    cache_read: Decimal
    cache_write: Decimal  # writing to the 5-minute cache: 1.25 times input

    def cost(self, usage: TokenUsage) -> Decimal:
        total = (
            usage.input_tokens * self.input
            + usage.output_tokens * self.output
            + usage.cache_read_tokens * self.cache_read
            + usage.cache_write_tokens * self.cache_write
        ) / _MILLION
        return total.quantize(_CENTS_OF_A_CENT, rounding=ROUND_CEILING)

    def worst_case(self, input_tokens: int, max_output_tokens: int) -> Decimal:
        """The most a call could cost: every input token at the dearest input rate
        (a cache write), and every allowed output token used."""
        dearest_input = max(self.input, self.cache_write)
        total = (input_tokens * dearest_input + max_output_tokens * self.output) / _MILLION
        return total.quantize(_CENTS_OF_A_CENT, rounding=ROUND_CEILING)


def _price(input: str, output: str, cache_read: str) -> ModelPrice:
    return ModelPrice(
        input=Decimal(input),
        output=Decimal(output),
        cache_read=Decimal(cache_read),
        cache_write=Decimal(input) * Decimal("1.25"),
    )


PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-5": _price("4", "20", "0.20"),
    "claude-sonnet-5-5": _price("2", "10", "0.10"),
    # Haiku 5.5 is left out until it's needed (spec 13.3: a cheaper triage model is
    # tried after the first full eval). Its price rises for prompts over 100K tokens,
    # which `worst_case` would have to account for.
}


class UnknownModel(Exception):  # noqa: N818  (reads better at the raise site)
    """A model with no entry in the price table."""


def price_of(model: str) -> ModelPrice:
    try:
        return PRICES[model]
    except KeyError:
        known = ", ".join(sorted(PRICES))
        raise UnknownModel(f"No price for model {model!r}; known models: {known}") from None
