"""Running the evaluation: planted bugs through the real pipeline, then scoring
(task 3.5, ARCHITECTURE.md 11).

For each planted bug and repeat the runner plants the bug in a fresh clone, files its
report as a new ticket in the eval database and runs the real worker (interface C:
`run_worker`) until the ticket waits on a person or reaches a final state. Triage runs
too, with the real model. The result is scored in fresh sandboxes. Then, if the plan
asks, the control gets the same bug in one model call and is scored the same way.

Before the bugs, the labelled triage requests are triaged with the pipeline paused:
triage still runs while paused (7.9), and the agent never starts on them.

The runner reads ticket state and makes only owner moves a person could make through
`transition()`: it cancels each ticket when its run is over, so a finished run's ticket
is never offered to triage as a duplicate's original, nor waiting in the queue.

The process's settings must already point at the eval database and workspaces
(`get_settings()` is what the sandbox code reads); `cuttlefish-eval` sets them.
"""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings, get_settings
from cuttlefish.db import create_engine, create_session_factory
from cuttlefish.db.models import (
    AcceptanceTest,
    ModelCall,
    Ticket,
    TicketTransition,
    TimelineEvent,
)
from cuttlefish.evaluation import control as control_run
from cuttlefish.evaluation.database import configure
from cuttlefish.evaluation.material import REPORT_TYPE, Bug, Material, TriageRequest
from cuttlefish.evaluation.planting import PlantedRepo, plant
from cuttlefish.evaluation.report import (
    AgentRow,
    ControlRow,
    Header,
    NotRun,
    Report,
    TriageRow,
    build_report,
)
from cuttlefish.evaluation.scoring import score_change, specified
from cuttlefish.evaluation.scoring_sandbox import ScoringBackend
from cuttlefish.evaluation.tagging import eval_tags
from cuttlefish.gateway import ModelGateway, make_client, ticket_spend
from cuttlefish.harness.sandbox import SandboxBackend
from cuttlefish.lifecycle.queue import enqueue
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import TransitionNotAllowed, create_ticket, transition
from cuttlefish.request_types import RequestType, load_request_types
from cuttlefish.sandbox import open_working_copy
from cuttlefish.sandbox.git import git
from cuttlefish.target_app import parse_target_app_config
from cuttlefish.target_app.config import CONFIG_FILE
from cuttlefish.worker.__main__ import run_worker

WORKER_LOGGER = "cuttlefish.worker"
logger = logging.getLogger("cuttlefish.evaluation")

# States in which the pipeline is still working on a ticket.
ACTIVE = frozenset(
    {
        State.RECEIVED,
        State.TRIAGING,
        State.QUEUED,
        State.SPECIFYING,
        State.IMPLEMENTING,
        State.VERIFYING,
        State.RE_VERIFYING,
    }
)
TRIAGE_OUTCOMES = {
    State.QUEUED: "actionable",
    State.DUPLICATE: "duplicate",
    State.NEEDS_MORE_INFO: "needs_more_info",
    State.OUT_OF_SCOPE: "out_of_scope",
}
FINISHED = "Evaluation run finished"
TRIAGE_SET = "(triage set)"  # how the triage set is named among runs not run


class EvalConfigError(Exception):
    """The process isn't set up for an evaluation run."""


@dataclass(frozen=True)
class RunPlan:
    tier: str
    bugs: tuple[Bug, ...]
    repeats: int = 1
    control: bool = False
    triage: bool = True
    ticket_spend_limit_usd: Decimal = Decimal(2)  # each planted bug's ticket
    control_spend_limit_usd: Decimal = Decimal("0.5")  # each control call's ticket
    triage_spend_limit_usd: Decimal = Decimal("0.1")  # each labelled triage request's ticket
    spend_cap_usd: Decimal | None = None  # the whole run; None for no cap
    run_timeout_s: float = 60 * 60  # per ticket, from filing to its last state


@dataclass
class Evaluation:
    """One evaluation run: the material, the plan and everything it runs with."""

    material: Material
    plan: RunPlan
    settings: Settings  # the eval database and workspaces, and the model
    source: str  # where to clone the target app from
    work_dir: Path  # for planted clones; under a folder Docker can mount
    scoring: ScoringBackend
    backend: SandboxBackend | None = None  # None: Docker sandboxes
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])


async def run_evaluation(evaluation: Evaluation) -> Report:
    """Run the plan and return its report. The eval database must be freshly migrated."""
    settings = evaluation.settings
    _check_process_settings(settings)
    started = datetime.now(UTC)
    request_type = load_request_types()[REPORT_TYPE]
    plan = evaluation.plan
    agent_rows: list[AgentRow] = []
    control_rows: list[ControlRow] = []
    not_run: list[NotRun] = []
    engine = create_engine(settings.database_url)
    sessions = create_session_factory(engine)
    try:
        triage: list[TriageRow] = []
        triage_cost = Decimal(0)
        requests = evaluation.material.triage
        if plan.triage and requests:
            short = await _over_cap(sessions, plan, len(requests) * plan.triage_spend_limit_usd)
            if short:
                not_run.append(NotRun(bug_id=TRIAGE_SET, repeat=0, why=short))
            else:
                with eval_tags(evaluation.run_id, TRIAGE_SET, 0):
                    triage, triage_cost = await _run_triage(evaluation, sessions, request_type)
        await configure(sessions, ticket_spend_limit_usd=plan.ticket_spend_limit_usd)
        client, model = make_client(settings)
        gateway = ModelGateway(
            client, model, sessions, max_output_tokens=settings.max_output_tokens
        )
        runs = [(bug, repeat) for bug in plan.bugs for repeat in range(1, plan.repeats + 1)]
        worst_case = plan.ticket_spend_limit_usd + (
            plan.control_spend_limit_usd if plan.control else Decimal(0)
        )
        for index, (bug, repeat) in enumerate(runs):
            if short := await _over_cap(sessions, plan, worst_case):
                not_run.extend(NotRun(bug_id=b.id, repeat=r, why=short) for b, r in runs[index:])
                logger.warning("Stopping: %s", short)
                break
            with eval_tags(evaluation.run_id, bug.id, repeat):
                planted = await plant(
                    evaluation.source,
                    evaluation.material.lock.commit,
                    bug,
                    evaluation.work_dir / f"{bug.id}-{repeat}",
                )
                agent_rows.append(
                    await _run_bug(evaluation, sessions, request_type, bug, repeat, planted)
                )
                if plan.control:
                    control_rows.append(
                        await _run_control(
                            evaluation, sessions, gateway, request_type, bug, repeat, planted
                        )
                    )
    finally:
        await engine.dispose()
    header = Header(
        run_id=evaluation.run_id,
        tier=plan.tier,
        model=settings.model,
        target_app_repository=evaluation.material.lock.repository,
        target_app_commit=evaluation.material.lock.commit,
        started_at=started,
        finished_at=datetime.now(UTC),
        bugs=tuple(bug.id for bug in plan.bugs),
        repeats=plan.repeats,
        control=plan.control,
        spend_cap_usd=plan.spend_cap_usd,
    )
    return build_report(header, agent_rows, control_rows, triage, not_run, triage_cost)


# --- Planted bugs -----------------------------------------------------------------------


async def _run_bug(
    evaluation: Evaluation,
    sessions: async_sessionmaker[AsyncSession],
    request_type: RequestType,
    bug: Bug,
    repeat: int,
    planted: PlantedRepo,
) -> AgentRow:
    async with sessions() as session, session.begin():
        ticket = await create_ticket(session, request_type, bug.report)
    ticket_id = ticket.id
    logger.info("Bug %s, repeat %s: ticket %s", bug.id, repeat, ticket_id)
    worker_settings = evaluation.settings.model_copy(
        update={"target_app_source": str(planted.path), "target_app_commit": planted.buggy}
    )
    with _WorkerErrors() as errors:
        timed_out = await _run_worker_until(
            worker_settings,
            evaluation.backend,
            lambda: _finished(sessions, ticket_id),
            evaluation.plan.run_timeout_s,
        )
    try:
        row = await _agent_row(evaluation, sessions, bug, repeat, planted, ticket_id, timed_out)
        if timed_out and errors.count:
            # The worker kept failing and the ticket never finished, so the run is
            # left out of the metrics and reported on its own (see AgentRow).
            row = row.model_copy(update={"worker_error": errors.summary()})
        return row
    finally:
        await _cancel(sessions, [ticket_id])


class _WorkerErrors(logging.Handler):
    """Counts the errors the worker logs while one bug runs. The worker catches every
    error in its loops and tries again (a sandbox Docker can't create, for example), so
    its log is the only place they show."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.count = 0
        self.last = ""

    def emit(self, record: logging.LogRecord) -> None:
        self.count += 1
        error = record.exc_info[1] if record.exc_info else None
        text = str(error) if error is not None else record.getMessage()
        self.last = text.splitlines()[0][:300] if text else type(error).__name__

    def summary(self) -> str:
        return f"the worker failed {self.count} time(s); last: {self.last}"

    def __enter__(self) -> _WorkerErrors:
        logging.getLogger(WORKER_LOGGER).addHandler(self)
        return self

    def __exit__(self, *_: object) -> None:
        logging.getLogger(WORKER_LOGGER).removeHandler(self)


async def _finished(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> bool:
    async with sessions() as session:
        state = await session.scalar(select(Ticket.state).where(Ticket.id == ticket_id))
        return state not in ACTIVE or await _triage_failed(session, ticket_id)


async def _agent_row(
    evaluation: Evaluation,
    sessions: async_sessionmaker[AsyncSession],
    bug: Bug,
    repeat: int,
    planted: PlantedRepo,
    ticket_id: int,
    timed_out: bool,
) -> AgentRow:
    async with sessions() as session:
        ticket = await session.get_one(Ticket, ticket_id)
        history = list(
            await session.scalars(
                select(TicketTransition)
                .where(TicketTransition.ticket_id == ticket_id)
                .order_by(TicketTransition.id)
            )
        )
        frozen = await session.scalar(
            select(AcceptanceTest).where(
                AcceptanceTest.ticket_id == ticket_id, AcceptanceTest.frozen
            )
        )
        cost = await ticket_spend(session, ticket_id)
        triage_failed = await _triage_failed(session, ticket_id)

    reached = ticket.state is State.PREVIEW_READY
    preview_at = next(
        (row.created_at for row in history if row.to_state is State.PREVIEW_READY), None
    )
    seconds = (preview_at - history[0].created_at).total_seconds() if preview_at else None
    notes = [_note(ticket, timed_out, triage_failed)]

    score = None
    spec_ok: bool | None = None
    if any(row.to_state is State.SPECIFYING for row in history):
        copy = await open_working_copy(ticket_id)
        rules = (await copy.config()).rules
        spec_ok = False
        if frozen is not None and frozen.failed_on_original:
            spec_ok = await specified(
                evaluation.scoring,
                planted.pinned_path,  # the working copy has no correct version (#45)
                pinned=planted.pinned,
                test_path=frozen.path,
                test_content=frozen.content,
            )
        if reached:
            score = await score_change(
                evaluation.scoring,
                copy.path,
                base=copy.base_commit,
                final=await copy.head(),
                bug=bug,
                regression=evaluation.material.regression,
                acceptance_dir=rules.acceptance_tests_dir,
            )
    return AgentRow(
        bug_id=bug.id,
        repeat=repeat,
        ticket_id=ticket_id,
        final_state=str(ticket.state),
        reached_preview=reached,
        fixed=score is not None and score.fixed,
        score=score,
        specified=spec_ok,
        escalated=ticket.state is State.NEEDS_OWNER,
        cost_usd=cost,
        seconds_to_preview=seconds,
        note="; ".join(note for note in notes if note),
    )


def _note(ticket: Ticket, timed_out: bool, triage_failed: bool) -> str:
    if timed_out:
        return f"timed out in {ticket.state}"
    if triage_failed:
        return "triage gave no usable answer"
    if ticket.state in TRIAGE_OUTCOMES.keys() - {State.QUEUED}:
        return f"triaged as {TRIAGE_OUTCOMES[ticket.state]}: {ticket.triage_reason or ''}"
    return ""


async def _run_control(
    evaluation: Evaluation,
    sessions: async_sessionmaker[AsyncSession],
    gateway: ModelGateway,
    request_type: RequestType,
    bug: Bug,
    repeat: int,
    planted: PlantedRepo,
) -> ControlRow:
    text = await git("show", f"{planted.buggy}:{CONFIG_FILE}", cwd=planted.path)
    rules = parse_target_app_config(text, CONFIG_FILE).rules
    fix = await control_run.run_control(
        gateway,
        sessions,
        request_type=request_type,
        report=bug.report,
        repo=planted.path,
        buggy=planted.buggy,
        rules=rules,
        branch=f"control-{repeat}",
        spend_limit_usd=evaluation.plan.control_spend_limit_usd,
    )
    score = None
    if fix.commit is not None:
        score = await score_change(
            evaluation.scoring,
            planted.path,
            base=planted.buggy,
            final=fix.commit,
            bug=bug,
            regression=evaluation.material.regression,
            acceptance_dir=rules.acceptance_tests_dir,
        )
    return ControlRow(
        bug_id=bug.id,
        repeat=repeat,
        fixed=score is not None and score.fixed,
        score=score,
        cost_usd=fix.cost_usd,
        note=fix.note,
    )


# --- Triage -----------------------------------------------------------------------------


async def _run_triage(
    evaluation: Evaluation,
    sessions: async_sessionmaker[AsyncSession],
    request_type: RequestType,
) -> tuple[list[TriageRow], Decimal]:
    """Triage every labelled request with the pipeline paused, then close them all.
    Returns the rows and what the triage calls cost."""
    requests = evaluation.material.triage
    await configure(sessions, paused=True)
    originals: dict[str, int] = {}
    labelled: dict[str, int] = {}
    async with sessions() as session, session.begin():
        for request in requests:
            if request.original is not None:
                originals[request.id] = await _open_original(session, request, request_type)
        for request in requests:
            ticket = await create_ticket(session, request_type, request.report)
            # One triage call each, held to the tier's triage allowance by the gateway.
            ticket.spend_limit_usd = evaluation.plan.triage_spend_limit_usd
            labelled[request.id] = ticket.id
    try:
        await _run_worker_until(
            evaluation.settings,
            evaluation.backend,
            lambda: _triaged(sessions, list(labelled.values())),
            evaluation.plan.run_timeout_s,
        )
        rows = [await _triage_row(sessions, request, labelled, originals) for request in requests]
        async with sessions() as session:
            cost = sum([await ticket_spend(session, i) for i in labelled.values()], Decimal(0))
        return rows, cost
    finally:
        await _cancel(sessions, [*originals.values(), *labelled.values()])
        await configure(sessions, paused=False)


async def _open_original(
    session: AsyncSession, request: TriageRequest, request_type: RequestType
) -> int:
    """An open ticket for a duplicate to match: filed and queued, as if triaged earlier."""
    assert request.original is not None  # noqa: S101
    ticket = await create_ticket(session, request_type, request.original)
    ticket = await transition(session, ticket, State.TRIAGING, "Triage started", Actor.SYSTEM)
    ticket = await enqueue(
        session, ticket, Stage.SPECIFY, "Seeded for the triage set", Actor.SYSTEM
    )
    return ticket.id


async def _triaged(sessions: async_sessionmaker[AsyncSession], ticket_ids: Sequence[int]) -> bool:
    async with sessions() as session:
        rows = await session.execute(
            select(Ticket.id, Ticket.state).where(Ticket.id.in_(ticket_ids))
        )
        states = dict(rows.all())
        for ticket_id in ticket_ids:
            if states[ticket_id] in (State.RECEIVED, State.TRIAGING) and not await _triage_failed(
                session, ticket_id
            ):
                return False
    return True


async def _triage_row(
    sessions: async_sessionmaker[AsyncSession],
    request: TriageRequest,
    labelled: dict[str, int],
    originals: dict[str, int],
) -> TriageRow:
    async with sessions() as session:
        ticket = await session.get_one(Ticket, labelled[request.id])
    actual = TRIAGE_OUTCOMES.get(ticket.state, "failed")
    correct = actual == request.expected
    reason = ticket.triage_reason or ""
    if correct and actual == "duplicate" and ticket.duplicate_of_id != originals.get(request.id):
        correct = False
        reason = f"named ticket {ticket.duplicate_of_id}, not its original; {reason}"
    return TriageRow(
        request_id=request.id,
        expected=request.expected,
        actual=actual,
        correct=correct,
        reason=reason,
    )


# --- Shared -----------------------------------------------------------------------------


async def _over_cap(
    sessions: async_sessionmaker[AsyncSession], plan: RunPlan, worst_case: Decimal
) -> str | None:
    """Why the next step can't start, or None if the cap covers its worst case. Every
    ticket is held to its spend limit by the gateway, so the limits of the tickets a step
    creates are the most it can spend, and the run can never pass its cap."""
    if plan.spend_cap_usd is None:
        return None
    async with sessions() as session:
        spent = Decimal(
            await session.scalar(select(func.coalesce(func.sum(ModelCall.cost_usd), 0))) or 0
        )
    left = plan.spend_cap_usd - spent
    if worst_case <= left:
        return None
    return (
        f"spend cap: ${left:.2f} of ${plan.spend_cap_usd:.2f} left, "
        f"and this could cost up to ${worst_case:.2f}"
    )


async def _run_worker_until(
    settings: Settings,
    backend: SandboxBackend | None,
    done: Callable[[], Awaitable[bool]],
    timeout_s: float,
) -> bool:
    """Run the real worker until `done()` holds; True if it timed out first. An error in
    the worker itself is raised, not hidden."""
    stop = asyncio.Event()
    worker = asyncio.create_task(run_worker(settings, backend=backend, stop=stop))
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    timed_out = False
    try:
        while not worker.done():
            if await done():
                break
            if loop.time() >= deadline:
                timed_out = True
                break
            await asyncio.wait({worker}, timeout=settings.worker_poll_seconds)
    finally:
        stop.set()
        await worker  # raises if the worker failed
    return timed_out


async def _triage_failed(session: AsyncSession, ticket_id: int) -> bool:
    found = await session.scalar(
        select(TimelineEvent.id)
        .where(TimelineEvent.ticket_id == ticket_id, TimelineEvent.kind == "triage_failed")
        .limit(1)
    )
    return found is not None


async def _cancel(sessions: async_sessionmaker[AsyncSession], ticket_ids: Sequence[int]) -> None:
    """Close each ticket that isn't closed yet, as the owner would."""
    for ticket_id in ticket_ids:
        async with sessions() as session, session.begin():
            ticket = await session.get_one(Ticket, ticket_id)
            with contextlib.suppress(TransitionNotAllowed):  # already closed
                await transition(session, ticket, State.CANCELLED, FINISHED, Actor.OWNER)


def _check_process_settings(settings: Settings) -> None:
    """The sandbox code reads `get_settings()`, so the process must match `settings`."""
    process = get_settings()
    if process.resolved_workspaces_dir() != settings.resolved_workspaces_dir():
        raise EvalConfigError(
            f"the process's workspaces ({process.resolved_workspaces_dir()}) aren't the "
            f"evaluation's ({settings.resolved_workspaces_dir()}); set CUTTLEFISH_WORKSPACES_DIR"
        )
    if process.database_url != settings.database_url:
        raise EvalConfigError(
            "the process's database isn't the evaluation's; set CUTTLEFISH_DATABASE_URL"
        )
