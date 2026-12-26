"""Tracing and the timeline (ARCHITECTURE.md section 9, ADR-0007).

Traces are for developers and may be sampled or lost. The timeline is product data and
must never be lost, so it lives in Postgres. `record_step()` writes both at once, so
the two can't drift apart:

    async with sessions() as session, session.begin():
        with record_step(session, ticket, "tests_run", "Ran the unit tests", OWNER, data):
            ...  # the work, inside the step's span

Each process calls `setup_tracing()` once at start-up. Spans are exported over OTLP
only when the standard `OTEL_EXPORTER_OTLP_ENDPOINT` (or
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`) variable is set; otherwise they are made and
dropped, which costs almost nothing.
"""

import os
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, Tracer
from opentelemetry.util.types import AttributeValue
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db.models import Ticket, TimelineEvent, Visibility

__all__ = ["exporting_traces", "get_tracer", "record_step", "setup_tracing", "span_attributes"]

TRACER_NAME = "cuttlefish"
_OTLP_VARIABLES = ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")


def setup_tracing(service_name: str) -> TracerProvider:
    """Install the process's tracer provider, exporting over OTLP only when configured."""
    provider = TracerProvider(resource=Resource.create({SERVICE_NAME: service_name}))
    if exporting_traces():
        # Imported here so a process that never exports doesn't load the exporter.
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    return provider


def exporting_traces() -> bool:
    """Whether `setup_tracing()` exports spans: an OTLP endpoint is configured."""
    return any(os.environ.get(name) for name in _OTLP_VARIABLES)


def get_tracer() -> Tracer:
    return trace.get_tracer(TRACER_NAME)


def span_attributes(prefix: str, data: Mapping[str, Any]) -> dict[str, AttributeValue]:
    """Flatten `data` into span attributes, keeping only values a span can hold."""
    attributes: dict[str, AttributeValue] = {}
    for key, value in data.items():
        if isinstance(value, str | bool | int | float):
            attributes[f"{prefix}.{key}"] = value
    return attributes


@contextmanager
def record_step(
    session: AsyncSession,
    ticket: Ticket | int,
    kind: str,
    message: str,
    visibility: Visibility,
    data: Mapping[str, Any] | None = None,
    *,
    tracer: Tracer | None = None,
) -> Generator[Span]:
    """Add a timeline event to `session` and open a span for the same step.

    The event is added to the caller's session and transaction, so it is kept exactly
    when the caller's work is committed. The span is current inside the `with` block,
    so spans started there (a tool run, a model call) are its children. `data` must be
    JSON-serialisable; its scalar values are also copied onto the span.
    """
    ticket_id = ticket if isinstance(ticket, int) else ticket.id
    payload = dict(data or {})
    session.add(
        TimelineEvent(
            ticket_id=ticket_id, kind=kind, visibility=visibility, message=message, data=payload
        )
    )
    attributes: dict[str, AttributeValue] = {
        "cuttlefish.ticket_id": ticket_id,
        "cuttlefish.step.kind": kind,
        "cuttlefish.step.message": message,
        "cuttlefish.step.visibility": visibility.value,
        **span_attributes("cuttlefish.step.data", payload),
    }
    with (tracer or get_tracer()).start_as_current_span(kind, attributes=attributes) as span:
        yield span
