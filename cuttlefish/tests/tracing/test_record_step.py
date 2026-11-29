"""`record_step()` writes the timeline event and the span together (ADR-0007)."""

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Tracer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import TimelineEvent, Visibility
from cuttlefish.tracing import record_step
from tests.lifecycle.helpers import new_ticket


@pytest.fixture
def spans() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def tracer(spans: InMemorySpanExporter) -> Tracer:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    return provider.get_tracer("tests")


async def steps(sessions: async_sessionmaker[AsyncSession]) -> list[TimelineEvent]:
    async with sessions() as session:
        query = select(TimelineEvent).where(TimelineEvent.kind != "state_changed")
        return list(await session.scalars(query.order_by(TimelineEvent.id)))


async def test_writes_the_event_and_the_span(
    session_factory: async_sessionmaker[AsyncSession],
    tracer: Tracer,
    spans: InMemorySpanExporter,
) -> None:
    data = {"command": "pnpm test:unit", "passed": 41, "failed": 1, "files": ["a.ts"]}
    async with session_factory() as session, session.begin():
        ticket = await new_ticket(session)
        with (
            record_step(
                session,
                ticket,
                "tests_run",
                "Ran the unit tests",
                Visibility.OWNER,
                data,
                tracer=tracer,
            ),
            tracer.start_as_current_span("run_command"),
        ):
            pass

    [event] = await steps(session_factory)
    assert (event.ticket_id, event.kind, event.visibility) == (
        ticket.id,
        "tests_run",
        Visibility.OWNER,
    )
    assert event.message == "Ran the unit tests"
    assert event.data == data

    child, step = spans.get_finished_spans()
    assert step.name == "tests_run"
    assert child.parent is not None
    assert step.context is not None
    assert child.parent.span_id == step.context.span_id
    assert dict(step.attributes or {}) == {
        "cuttlefish.ticket_id": ticket.id,
        "cuttlefish.step.kind": "tests_run",
        "cuttlefish.step.message": "Ran the unit tests",
        "cuttlefish.step.visibility": "owner",
        # Scalars are copied onto the span; lists stay only in the timeline.
        "cuttlefish.step.data.command": "pnpm test:unit",
        "cuttlefish.step.data.passed": 41,
        "cuttlefish.step.data.failed": 1,
    }


async def test_the_event_is_rolled_back_with_the_callers_work(
    session_factory: async_sessionmaker[AsyncSession], tracer: Tracer
) -> None:
    async with session_factory() as session, session.begin():
        ticket = await new_ticket(session)

    async def step_that_fails() -> None:
        async with session_factory() as session, session.begin():
            with record_step(
                session, ticket.id, "file_read", "Read a file", Visibility.OWNER, tracer=tracer
            ):
                pass
            raise RuntimeError("the step's work failed")

    with pytest.raises(RuntimeError):
        await step_that_fails()

    assert await steps(session_factory) == []
