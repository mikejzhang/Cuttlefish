"""Fixtures for gateway tests: an in-memory span exporter and a fake-model gateway."""

from collections.abc import Callable, Sequence

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Tracer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.gateway import ModelGateway
from cuttlefish.gateway.fake import FakeModel, FakeReply

MODEL = "claude-opus-5-5"


@pytest.fixture
def spans() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def tracer(spans: InMemorySpanExporter) -> Tracer:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    return provider.get_tracer("tests")


type MakeGateway = Callable[..., tuple[ModelGateway, FakeModel]]


@pytest.fixture
def make_gateway(session_factory: async_sessionmaker[AsyncSession], tracer: Tracer) -> MakeGateway:
    """A gateway over a fake model with the given replies per stage."""

    def make(
        stages: dict[str, Sequence[FakeReply]], *, max_output_tokens: int = 1000
    ) -> tuple[ModelGateway, FakeModel]:
        fake = FakeModel(MODEL, stages)
        gateway = ModelGateway(
            fake, MODEL, session_factory, max_output_tokens=max_output_tokens, tracer=tracer
        )
        return gateway, fake

    return make
