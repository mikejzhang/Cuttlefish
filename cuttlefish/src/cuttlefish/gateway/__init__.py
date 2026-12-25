"""The model gateway: the only way to call a model (ARCHITECTURE.md section 5, ADR-0005).
Typical use:

    client, model = make_client(settings)        # anthropic:<id> or fake:<path>
    gateway = ModelGateway(client, model, sessions, max_output_tokens=16_000)
    message = await gateway.call(ticket.id, "implement", ModelRequest(messages=...))
"""

from cuttlefish.gateway.clients import (
    AnthropicClient,
    Effort,
    ModelCallSpec,
    ModelClient,
    ModelRequest,
    make_client,
)
from cuttlefish.gateway.gateway import (
    CONTEXT_WINDOW,
    BudgetExceeded,
    ContextTooLong,
    ModelGateway,
    ticket_spend,
)
from cuttlefish.gateway.prices import PRICES, ModelPrice, TokenUsage, UnknownModel, price_of

__all__ = [
    "CONTEXT_WINDOW",
    "PRICES",
    "AnthropicClient",
    "BudgetExceeded",
    "ContextTooLong",
    "Effort",
    "ModelCallSpec",
    "ModelClient",
    "ModelGateway",
    "ModelPrice",
    "ModelRequest",
    "TokenUsage",
    "UnknownModel",
    "make_client",
    "price_of",
    "ticket_spend",
]
