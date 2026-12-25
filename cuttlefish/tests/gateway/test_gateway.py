"""The model gateway (ARCHITECTURE.md section 5): budget first, spend recorded, a span."""

from decimal import Decimal

import pytest
from anthropic.types import MessageParam
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import ModelCall, Ticket
from cuttlefish.gateway import (
    CONTEXT_WINDOW,
    BudgetExceeded,
    ContextTooLong,
    ModelCallSpec,
    ModelGateway,
    ModelRequest,
    UnknownModel,
    price_of,
    ticket_spend,
)
from cuttlefish.gateway.fake import FakeModel, FakeReply, FakeUsage
from tests.gateway.conftest import MODEL, MakeGateway
from tests.lifecycle.helpers import new_ticket

REQUEST = ModelRequest(messages=[{"role": "user", "content": "Is this a bug?"}])
REPLY = FakeReply(
    content=({"type": "text", "text": "Yes."},),
    usage=FakeUsage(input_tokens=1000, output_tokens=200, cache_read_input_tokens=50),
)


async def make_ticket(sessions: async_sessionmaker[AsyncSession], limit: str = "2") -> int:
    async with sessions() as session, session.begin():
        ticket = await new_ticket(session)
        ticket.spend_limit_usd = Decimal(limit)
        return ticket.id


async def model_calls(sessions: async_sessionmaker[AsyncSession]) -> list[ModelCall]:
    async with sessions() as session:
        return list(await session.scalars(select(ModelCall).order_by(ModelCall.id)))


async def test_a_call_records_its_spend(
    session_factory: async_sessionmaker[AsyncSession], make_gateway: MakeGateway
) -> None:
    ticket_id = await make_ticket(session_factory)
    gateway, _ = make_gateway({"triage": [REPLY]})

    message = await gateway.call(ticket_id, "triage", REQUEST)

    assert message.content[0].type == "text"
    [row] = await model_calls(session_factory)
    assert (row.ticket_id, row.stage, row.model) == (ticket_id, "triage", MODEL)
    assert (row.input_tokens, row.output_tokens, row.cache_read_tokens) == (1000, 200, 50)
    # 1000 at $4/M + 200 at $20/M + 50 at $0.20/M
    assert row.cost_usd == Decimal("0.008010")
    assert row.duration_ms >= 0
    async with session_factory() as session:
        assert await ticket_spend(session, ticket_id) == Decimal("0.008010")


async def test_a_call_that_could_go_over_budget_is_refused(
    session_factory: async_sessionmaker[AsyncSession], make_gateway: MakeGateway
) -> None:
    gateway, fake = make_gateway({"triage": [REPLY]}, max_output_tokens=1000)
    spec = ModelCallSpec(MODEL, "triage", 1000, REQUEST)
    worst_case = price_of(MODEL).worst_case(await fake.count_tokens(spec), 1000)

    # Spend the limit down to just under one worst-case call.
    ticket_id = await make_ticket(session_factory, limit=str(Decimal("0.5") + worst_case))
    async with session_factory() as session, session.begin():
        session.add(
            ModelCall(
                ticket_id=ticket_id,
                stage="specify",
                model=MODEL,
                input_tokens=0,
                output_tokens=0,
                cost_usd=Decimal("0.5") + Decimal("0.000001"),
                duration_ms=1,
            )
        )

    with pytest.raises(BudgetExceeded) as refused:
        await gateway.call(ticket_id, "triage", REQUEST)

    assert refused.value.worst_case == worst_case
    assert fake.calls == []  # the model was never called
    assert len(await model_calls(session_factory)) == 1


async def test_a_call_that_fits_the_budget_exactly_goes_ahead(
    session_factory: async_sessionmaker[AsyncSession], make_gateway: MakeGateway
) -> None:
    gateway, fake = make_gateway({"triage": [REPLY]}, max_output_tokens=1000)
    spec = ModelCallSpec(MODEL, "triage", 1000, REQUEST)
    worst_case = price_of(MODEL).worst_case(await fake.count_tokens(spec), 1000)
    ticket_id = await make_ticket(session_factory, limit=str(worst_case))

    await gateway.call(ticket_id, "triage", REQUEST)

    assert len(fake.calls) == 1


async def test_spend_is_kept_when_the_caller_fails_afterwards(
    session_factory: async_sessionmaker[AsyncSession], make_gateway: MakeGateway
) -> None:
    ticket_id = await make_ticket(session_factory)
    gateway, _ = make_gateway({"implement": [REPLY]})

    async def work_that_crashes() -> None:
        async with session_factory() as session, session.begin():
            await session.execute(
                update(Ticket).where(Ticket.id == ticket_id).values(base_commit="abc")
            )
            await gateway.call(ticket_id, "implement", REQUEST)
            raise RuntimeError("crash after the model call")

    with pytest.raises(RuntimeError, match="crash"):
        await work_that_crashes()

    [row] = await model_calls(session_factory)
    assert row.stage == "implement"
    async with session_factory() as session:
        ticket = await session.get_one(Ticket, ticket_id)
        assert ticket.base_commit is None  # the caller's own work was rolled back


async def test_the_span_has_the_generative_ai_attributes(
    session_factory: async_sessionmaker[AsyncSession],
    make_gateway: MakeGateway,
    spans: InMemorySpanExporter,
) -> None:
    ticket_id = await make_ticket(session_factory)
    gateway, _ = make_gateway({"triage": [REPLY]}, max_output_tokens=500)

    await gateway.call(ticket_id, "triage", REQUEST)

    [span] = spans.get_finished_spans()
    assert span.name == f"chat {MODEL}"
    assert dict(span.attributes or {}) | {"cuttlefish.duration_ms": 0} == {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "fake",
        "gen_ai.request.model": MODEL,
        "gen_ai.request.max_tokens": 500,
        "gen_ai.response.id": "msg_fake_triage_0",
        "gen_ai.response.model": MODEL,
        "gen_ai.response.finish_reasons": ("end_turn",),
        "gen_ai.usage.input_tokens": 1000,
        "gen_ai.usage.output_tokens": 200,
        "gen_ai.usage.cache_read.input_tokens": 50,
        "gen_ai.usage.cache_creation.input_tokens": 0,
        "cuttlefish.ticket_id": ticket_id,
        "cuttlefish.stage": "triage",
        "cuttlefish.cost_usd": "0.008010",
        "cuttlefish.duration_ms": 0,
        "cuttlefish.budget.spent_usd": "0",
        "cuttlefish.budget.limit_usd": "2.000000",
        "cuttlefish.budget.worst_case_usd": span.attributes["cuttlefish.budget.worst_case_usd"],  # pyright: ignore[reportOptionalSubscript]
    }


async def test_a_refused_call_marks_its_span_as_an_error(
    session_factory: async_sessionmaker[AsyncSession],
    make_gateway: MakeGateway,
    spans: InMemorySpanExporter,
) -> None:
    ticket_id = await make_ticket(session_factory, limit="0")
    gateway, _ = make_gateway({"triage": [REPLY]})

    with pytest.raises(BudgetExceeded):
        await gateway.call(ticket_id, "triage", REQUEST)

    [span] = spans.get_finished_spans()
    assert span.status.status_code is StatusCode.ERROR


async def test_output_is_capped_at_the_configured_maximum(
    session_factory: async_sessionmaker[AsyncSession], make_gateway: MakeGateway
) -> None:
    ticket_id = await make_ticket(session_factory)
    gateway, fake = make_gateway({"triage": [REPLY, REPLY]}, max_output_tokens=300)
    second: list[MessageParam] = [
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
        {"role": "user", "content": "c"},
    ]

    await gateway.call(ticket_id, "triage", ModelRequest(REQUEST.messages, max_tokens=5000))
    await gateway.call(ticket_id, "triage", ModelRequest(second, max_tokens=100))

    assert [call.max_tokens for call in fake.calls] == [300, 100]


async def test_a_ticket_that_doesnt_exist_is_an_error(make_gateway: MakeGateway) -> None:
    gateway, _ = make_gateway({"triage": [REPLY]})
    with pytest.raises(LookupError, match="Ticket 999"):
        await gateway.call(999, "triage", REQUEST)


def test_a_model_without_a_price_is_refused_at_start_up(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake = FakeModel("claude-mystery-1", {})
    with pytest.raises(UnknownModel):
        ModelGateway(fake, "claude-mystery-1", session_factory, max_output_tokens=100)


async def test_a_call_too_long_for_the_context_window_is_refused(
    session_factory: async_sessionmaker[AsyncSession],
    make_gateway: MakeGateway,
    spans: InMemorySpanExporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket_id = await make_ticket(session_factory, limit="1000")
    gateway, fake = make_gateway({"implement": [REPLY]}, max_output_tokens=1000)

    async def huge(spec: ModelCallSpec) -> int:
        return CONTEXT_WINDOW - 999  # with 1000 output tokens, one too many

    monkeypatch.setattr(fake, "count_tokens", huge)

    with pytest.raises(ContextTooLong) as refused:
        await gateway.call(ticket_id, "implement", REQUEST)

    assert (refused.value.input_tokens, refused.value.max_tokens) == (CONTEXT_WINDOW - 999, 1000)
    assert fake.calls == []
    assert await model_calls(session_factory) == []
    [span] = spans.get_finished_spans()
    assert span.status.status_code is StatusCode.ERROR


async def test_a_refusal_is_recorded_with_its_category(
    session_factory: async_sessionmaker[AsyncSession],
    make_gateway: MakeGateway,
    spans: InMemorySpanExporter,
) -> None:
    ticket_id = await make_ticket(session_factory)
    refusal = FakeReply(
        content=({"type": "text", "text": ""},),
        stop_reason="refusal",
        stop_details={"type": "refusal", "category": "cyber", "explanation": None},
        usage=FakeUsage(input_tokens=1000, output_tokens=5),
    )
    gateway, _ = make_gateway({"implement": [refusal]})

    message = await gateway.call(ticket_id, "implement", REQUEST)

    assert message.stop_reason == "refusal"
    assert len(await model_calls(session_factory)) == 1  # a refused call still costs
    [span] = spans.get_finished_spans()
    attributes = dict(span.attributes or {})
    assert attributes["gen_ai.response.finish_reasons"] == ("refusal",)
    assert attributes["cuttlefish.refusal.category"] == "cyber"
