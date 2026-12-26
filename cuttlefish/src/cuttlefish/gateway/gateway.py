"""The model gateway: the only code that calls a model (ARCHITECTURE.md section 5).

Every call, in every stage and in triage, goes through `ModelGateway.call()`, which:

1. **checks the budget**: refuses the call if the ticket's spend so far plus the
   call's worst-case cost (its input at the dearest rate, and every allowed output
   token) could go over the ticket's spend limit;
2. **calls the model**;
3. **records the spend** at once, in a `model_calls` row committed in its own
   transaction, so it is kept even if the caller fails straight afterwards (spec
   section 8);
4. **emits a span** with OpenTelemetry's generative AI attribute names.

A call whose input and output couldn't fit in the model's context window is refused
before it is made (`ContextTooLong`), like one over budget: the API would only reject
it, and a conversation never gets shorter by itself.

v1 works on one ticket at a time (spec 7.4), and triage and the agent never call for
the same ticket at once, so the budget check doesn't need a lock.
"""

import time
from decimal import Decimal

from anthropic.types import Message
from opentelemetry.trace import Status, StatusCode, Tracer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import ModelCall, Ticket
from cuttlefish.gateway.clients import ModelCallSpec, ModelClient, ModelRequest
from cuttlefish.gateway.prices import ModelPrice, TokenUsage, price_of
from cuttlefish.tracing import get_tracer

__all__ = ["CONTEXT_WINDOW", "BudgetExceeded", "ContextTooLong", "ModelGateway", "ticket_spend"]

# Every model in the price table has a context window of a million tokens.
CONTEXT_WINDOW = 1_000_000


class BudgetExceeded(Exception):  # noqa: N818  (reads better at the raise site)
    """The call could take the ticket over its spend limit, so it wasn't made."""

    def __init__(self, ticket_id: int, spent: Decimal, worst_case: Decimal, limit: Decimal):
        self.ticket_id = ticket_id
        self.spent = spent
        self.worst_case = worst_case
        self.limit = limit
        super().__init__(
            f"Ticket {ticket_id} has spent ${spent} of ${limit}; a call that could cost "
            f"${worst_case} might go over"
        )


class ContextTooLong(Exception):  # noqa: N818  (reads better at the raise site)
    """The call's input and output couldn't fit in the context window, so it wasn't made."""

    def __init__(self, ticket_id: int, input_tokens: int, max_tokens: int):
        self.ticket_id = ticket_id
        self.input_tokens = input_tokens
        self.max_tokens = max_tokens
        super().__init__(
            f"Ticket {ticket_id}: {input_tokens} input tokens and up to {max_tokens} output "
            f"tokens don't fit in the {CONTEXT_WINDOW}-token context window"
        )


async def ticket_spend(session: AsyncSession, ticket_id: int) -> Decimal:
    """What a ticket has spent on model calls so far."""
    total = await session.scalar(
        select(func.coalesce(func.sum(ModelCall.cost_usd), 0)).where(
            ModelCall.ticket_id == ticket_id
        )
    )
    return Decimal(total or 0)


class ModelGateway:
    def __init__(
        self,
        client: ModelClient,
        model: str,
        sessions: async_sessionmaker[AsyncSession],
        *,
        max_output_tokens: int,
        tracer: Tracer | None = None,
    ) -> None:
        self._client = client
        self._model = model
        self._price: ModelPrice = price_of(model)  # raises UnknownModel straight away
        self._sessions = sessions
        self._max_output_tokens = max_output_tokens
        self._tracer = tracer or get_tracer()

    @property
    def model(self) -> str:
        return self._model

    async def call(self, ticket_id: int, stage: str, request: ModelRequest) -> Message:
        """Make one model call for `ticket_id`, or raise `BudgetExceeded` or
        `ContextTooLong`."""
        max_tokens = min(request.max_tokens or self._max_output_tokens, self._max_output_tokens)
        spec = ModelCallSpec(model=self._model, stage=stage, max_tokens=max_tokens, request=request)
        with self._tracer.start_as_current_span(
            f"chat {self._model}",
            attributes={
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": self._client.provider,
                "gen_ai.request.model": self._model,
                "gen_ai.request.max_tokens": max_tokens,
                "cuttlefish.ticket_id": ticket_id,
                "cuttlefish.stage": stage,
            },
        ) as span:
            spent, limit = await self._spend_and_limit(ticket_id)
            input_tokens = await self._client.count_tokens(spec)
            if input_tokens + max_tokens > CONTEXT_WINDOW:
                span.set_status(Status(StatusCode.ERROR, "context too long"))
                raise ContextTooLong(ticket_id, input_tokens, max_tokens)
            worst_case = self._price.worst_case(input_tokens, max_tokens)
            span.set_attribute("cuttlefish.budget.spent_usd", str(spent))
            span.set_attribute("cuttlefish.budget.limit_usd", str(limit))
            span.set_attribute("cuttlefish.budget.worst_case_usd", str(worst_case))
            if spent + worst_case > limit:
                span.set_status(Status(StatusCode.ERROR, "budget exceeded"))
                raise BudgetExceeded(ticket_id, spent, worst_case, limit)

            started = time.monotonic()
            message = await self._client.create(spec)
            duration_ms = round((time.monotonic() - started) * 1000)

            usage = TokenUsage(
                input_tokens=message.usage.input_tokens,
                output_tokens=message.usage.output_tokens,
                cache_read_tokens=message.usage.cache_read_input_tokens or 0,
                cache_write_tokens=message.usage.cache_creation_input_tokens or 0,
            )
            cost = self._price.cost(usage)
            await self._record(ticket_id, stage, usage, cost, duration_ms)

            span.set_attributes(
                {
                    "gen_ai.response.id": message.id,
                    "gen_ai.response.model": message.model,
                    "gen_ai.response.finish_reasons": [message.stop_reason or "unknown"],
                    "gen_ai.usage.input_tokens": usage.input_tokens,
                    "gen_ai.usage.output_tokens": usage.output_tokens,
                    "gen_ai.usage.cache_read.input_tokens": usage.cache_read_tokens,
                    "gen_ai.usage.cache_creation.input_tokens": usage.cache_write_tokens,
                    "cuttlefish.cost_usd": str(cost),
                    "cuttlefish.duration_ms": duration_ms,
                }
            )
            if message.stop_details is not None and message.stop_details.category:
                span.set_attribute("cuttlefish.refusal.category", message.stop_details.category)
            return message

    async def _spend_and_limit(self, ticket_id: int) -> tuple[Decimal, Decimal]:
        async with self._sessions() as session:
            limit = await session.scalar(
                select(Ticket.spend_limit_usd).where(Ticket.id == ticket_id)
            )
            if limit is None:
                raise LookupError(f"Ticket {ticket_id} doesn't exist")
            return await ticket_spend(session, ticket_id), limit

    async def _record(
        self, ticket_id: int, stage: str, usage: TokenUsage, cost: Decimal, duration_ms: int
    ) -> None:
        # Its own transaction, committed before returning: spend is never lost (spec 8).
        async with self._sessions() as session, session.begin():
            session.add(
                ModelCall(
                    ticket_id=ticket_id,
                    stage=stage,
                    model=self._model,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_tokens=usage.cache_read_tokens,
                    cache_write_tokens=usage.cache_write_tokens,
                    cost_usd=cost,
                    duration_ms=duration_ms,
                )
            )
