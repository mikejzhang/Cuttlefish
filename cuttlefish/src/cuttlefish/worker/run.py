"""`cuttlefish-run`: take one report file through the pipeline, in this process.

    cuttlefish-run report.yml --source ../cuttlefish-standin --commit c64f86a

It creates a ticket from the report (a YAML mapping of the bug type's fields, checked
with `validate_submission()`: PLAN.md interface B), then runs the worker, triage and
the agent stages, until the ticket waits on a person or reaches a final state: usually
*Preview ready*, or *Needs more info*, *Needs owner* or *Failed*. It prints the outcome,
what each stage spent, how long it took, and the trace of each stage run and triage,
with a link to Jaeger when traces are exported (`OTEL_EXPORTER_OTLP_ENDPOINT`).

It refuses to start while other tickets are waiting on the worker, or the pipeline is
paused, so it only ever works on its own ticket. Settings (the database, the model,
limits) come from the environment as for `cuttlefish-worker`; `--source` and
`--commit` choose the target app.

The exit code is 0 when the ticket reached *Preview ready*, 1 when it stopped anywhere
else, and 2 when the run couldn't start.
"""

import asyncio
import contextlib
import logging
import signal
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Annotated, cast

import typer
import yaml
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from sqlalchemy import Exists, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings, get_settings
from cuttlefish.db import create_engine, create_session_factory
from cuttlefish.db.models import ModelCall, Ticket, TicketTransition, TimelineEvent
from cuttlefish.harness.sandbox import SandboxBackend
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import AGENT_STATES, State
from cuttlefish.lifecycle.transitions import create_ticket
from cuttlefish.request_types import InvalidSubmission, load_request_types, validate_submission
from cuttlefish.tracing import exporting_traces, setup_tracing
from cuttlefish.worker.__main__ import LOG_FORMAT, run_worker

__all__ = ["RunError", "RunResult", "app", "main", "read_report", "run_report"]

# While a ticket is in one of these, the worker still has work to do on it.
WORKING = frozenset({State.RECEIVED, State.TRIAGING, State.QUEUED, *AGENT_STATES})
REQUEST_TYPE = "bug"  # the only request type in v1
# The owner-only event that explains each state better than the move's reason.
_OWNER_DETAIL = {
    State.TRIAGING: "triage_failed",
    State.NEEDS_OWNER: "needs_owner",
    State.FAILED: "stage_failed",
}


class RunError(Exception):
    """The run couldn't start: a bad report, other work waiting, or a paused pipeline."""


@dataclass
class RunResult:
    ticket_id: int
    state: State
    reason: str  # why it stopped: its last transition's reason, or why triage failed
    spend: dict[str, Decimal]  # per stage, from model_calls
    seconds: float
    trace_ids: list[str] = field(default_factory=list[str])  # one per stage run and triage

    @property
    def total_spend(self) -> Decimal:
        return sum(self.spend.values(), Decimal(0))

    def lines(self, jaeger_url: str | None = None) -> list[str]:
        """The result as `cuttlefish-run` prints it, with Jaeger links if given."""
        lines = [
            f"Ticket {self.ticket_id}: {self.state}",
            f"  {self.reason}",
            f"Time: {self.seconds:.0f} s",
            f"Spend: ${self.total_spend}",
            *(f"  {stage}: ${cost}" for stage, cost in self.spend.items()),
            "Traces:" if self.trace_ids else "Traces: none recorded",
        ]
        for trace_id in self.trace_ids:
            link = f"  {jaeger_url.rstrip('/')}/trace/{trace_id}" if jaeger_url else ""
            lines.append(f"  {trace_id}{link}")
        return lines


def read_report(path: Path) -> dict[str, str]:
    """A report file's fields, checked against the bug request type (interface B)."""
    try:
        data: object = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as error:
        raise RunError(f"Can't read {path}: {error}") from error
    if not isinstance(data, dict):
        raise RunError(f"{path} must be a mapping of field names to text")
    fields = {str(key): value for key, value in cast(dict[object, object], data).items()}
    try:
        return validate_submission(load_request_types()[REQUEST_TYPE], fields)
    except InvalidSubmission as error:
        raise RunError(f"{path} is not a valid {REQUEST_TYPE} report: {error}") from error


class _RootSpans(SpanProcessor):
    """Collects the trace IDs of one ticket's root spans: its stage runs and triage."""

    def __init__(self) -> None:
        self.ticket_id: int | None = None
        self.trace_ids: list[str] = []

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        pass

    def on_end(self, span: ReadableSpan) -> None:
        attributes = span.attributes or {}
        if (
            self.ticket_id is not None
            and span.parent is None
            and span.context is not None
            and attributes.get("cuttlefish.ticket_id") == self.ticket_id
        ):
            self.trace_ids.append(trace.format_trace_id(span.context.trace_id))


async def run_report(
    settings: Settings,
    report: dict[str, str],
    *,
    source: str,
    commit: str,
    spend_limit: Decimal | None = None,
    backend: SandboxBackend | None = None,
    tracer_provider: TracerProvider | None = None,
    stop: asyncio.Event | None = None,
) -> RunResult:
    """Create a ticket from `report` and run the worker until it no longer needs it.
    Setting `stop` ends the run early, cleanly, as for the worker."""
    settings = settings.model_copy(
        update={"target_app_source": source, "target_app_commit": commit}
    )
    roots = _RootSpans()
    if tracer_provider is not None:
        tracer_provider.add_span_processor(roots)
    engine = create_engine(settings.database_url)
    sessions = create_session_factory(engine)
    try:
        ticket_id = await _create(sessions, report, spend_limit)
        roots.ticket_id = ticket_id
        stop = stop or asyncio.Event()
        started = time.monotonic()
        await asyncio.gather(
            run_worker(settings, backend=backend, stop=stop),
            _watch(sessions, ticket_id, stop, settings.worker_poll_seconds),
        )
        result = await _result(sessions, ticket_id, time.monotonic() - started)
    finally:
        roots.ticket_id = None  # a provider can't drop a processor; this makes it inert
        await engine.dispose()
    result.trace_ids = list(roots.trace_ids)
    return result


async def _create(
    sessions: async_sessionmaker[AsyncSession], report: dict[str, str], limit: Decimal | None
) -> int:
    async with sessions() as session, session.begin():
        if (await load_owner_settings(session)).paused:
            raise RunError("The pipeline is paused; unpause it before running a report")
        waiting = list(
            await session.scalars(
                select(Ticket.id).where(Ticket.state.in_(WORKING)).order_by(Ticket.id)
            )
        )
        if waiting:
            raise RunError(
                f"Other tickets are waiting on the worker: {', '.join(map(str, waiting))}. "
                "Cancel them first, or use a database of its own"
            )
        ticket = await create_ticket(session, load_request_types()[REQUEST_TYPE], report)
        if limit is not None:
            ticket.spend_limit_usd = limit
        return ticket.id


async def _watch(
    sessions: async_sessionmaker[AsyncSession], ticket_id: int, stop: asyncio.Event, poll: float
) -> None:
    """Stop the worker once the ticket waits on a person or is final, or once its triage
    failed (it then stays in *Triaging* for the owner, and the worker won't retry it)."""
    while not stop.is_set():
        async with sessions() as session:
            state = await session.scalar(select(Ticket.state).where(Ticket.id == ticket_id))
            triage_failed = await session.scalar(select(_triage_failed(ticket_id)))
        if state not in WORKING or triage_failed:
            stop.set()
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), poll)


def _triage_failed(ticket_id: int) -> Exists:
    return exists().where(
        TimelineEvent.ticket_id == ticket_id, TimelineEvent.kind == "triage_failed"
    )


async def _result(
    sessions: async_sessionmaker[AsyncSession], ticket_id: int, seconds: float
) -> RunResult:
    async with sessions() as session:
        ticket = await session.get_one(Ticket, ticket_id)
        reason = await session.scalar(
            select(TicketTransition.reason)
            .where(TicketTransition.ticket_id == ticket_id)
            .order_by(TicketTransition.id.desc())
            .limit(1)
        )
        # Print what the owner would read: the technical detail where the requester
        # gets a plain sentence (worker.agent), or why triage failed.
        detail_kind = _OWNER_DETAIL.get(ticket.state)
        if detail_kind is not None:
            reason = (
                await session.scalar(
                    select(TimelineEvent.message)
                    .where(TimelineEvent.ticket_id == ticket_id, TimelineEvent.kind == detail_kind)
                    .order_by(TimelineEvent.id.desc())
                    .limit(1)
                )
                or reason
            )
        rows = await session.execute(
            select(ModelCall.stage, func.sum(ModelCall.cost_usd))
            .where(ModelCall.ticket_id == ticket_id)
            .group_by(ModelCall.stage)
            .order_by(func.min(ModelCall.id))
        )
    return RunResult(
        ticket_id=ticket_id,
        state=ticket.state,
        reason=reason or "",
        spend={stage: Decimal(total) for stage, total in rows},
        seconds=seconds,
    )


# --- The command -------------------------------------------------------------------------

app = typer.Typer(add_completion=False)


@app.command()
def run(
    report: Annotated[Path, typer.Argument(help="The report: a YAML mapping of the bug fields.")],
    source: Annotated[str, typer.Option(help="The target app's repository: a path or URL.")],
    commit: Annotated[str, typer.Option(help="The commit to start from.")] = "HEAD",
    spend_limit: Annotated[
        Decimal | None, typer.Option(help="This ticket's spend limit, in dollars.")
    ] = None,
    jaeger_url: Annotated[
        str, typer.Option(help="Jaeger's web UI, for links to the traces.")
    ] = "http://localhost:16686",
) -> None:
    """Take one report through triage, Specify and Implement, and print what happened."""
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    provider = setup_tracing("cuttlefish-run")
    try:
        fields = read_report(report)
        result = asyncio.run(_run(fields, source, commit, spend_limit, provider))
    except RunError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2) from None
    finally:
        provider.shutdown()  # sends the spans still waiting to be exported
    for line in result.lines(jaeger_url if exporting_traces() else None):
        typer.echo(line)
    raise typer.Exit(0 if result.state is State.PREVIEW_READY else 1)


async def _run(
    fields: dict[str, str],
    source: str,
    commit: str,
    spend_limit: Decimal | None,
    provider: TracerProvider,
) -> RunResult:
    """`run_report`, stopped cleanly on SIGINT or SIGTERM, as `cuttlefish-worker` is."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    return await run_report(
        get_settings(),
        fields,
        source=source,
        commit=commit,
        spend_limit=spend_limit,
        tracer_provider=provider,
        stop=stop,
    )


def main() -> None:
    app()
