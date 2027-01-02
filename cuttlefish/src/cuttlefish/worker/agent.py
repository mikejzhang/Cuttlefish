"""The agent loop: one ticket at a time through Specify and Implement (ARCHITECTURE.md
4, 10).

Each round, the worker resumes a ticket already in an agent stage (after a restart or
an unpause), or claims the oldest queued one, and runs that stage's graph. It drives
the graph **one node at a time**, and before every node it checks:

- the pause flag and the ticket's state (spec 7.9): if paused, or the ticket has left
  the stage (the owner cancelled it), it stops; the last node's checkpoint is saved;
- the verify boundary: *Implementing → Verifying* just before `verify` runs, and
  *Verifying → Implementing* after a failed verify with attempts left.

When the graph ends, its outcome becomes one lifecycle transition, made with
`transition()` (ADR-0004). When Specify succeeds, the acceptance tests it ran are saved
in the same transaction, the last one frozen (7.3), so a ticket never reaches
*Implementing* without its frozen test.

On resume, the working copy is reset to the commit the latest checkpoint recorded
(4.3), so files and agent memory match. At most the node that was running repeats.

Each stage run is the root span of its own trace (ARCHITECTURE.md 9, PLAN.md interface
D), with the ticket, the stage and the run number; a run resumed after a restart or an
unpause starts a new trace with the same attributes. A fresh run's first message says
why it is running (PLAN.md interface A'): the owner's note, a rejection comment, or why
re-verifying failed, read from the ticket's latest move into *Queued* (`run_brief()`).
"""

# LangGraph ships without type information, so its calls look partly unknown.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false

import asyncio
import logging
from collections.abc import Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, replace
from typing import Any, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from opentelemetry.context import Context
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.changes import ChangeSize, change_size, is_large
from cuttlefish.config import Settings
from cuttlefish.db.models import (
    AcceptanceTest,
    Rejection,
    Ticket,
    TicketTransition,
    Visibility,
)
from cuttlefish.gateway import ModelGateway
from cuttlefish.harness import implement, specify
from cuttlefish.harness.checkpoints import checkpoint_config
from cuttlefish.harness.implement import VERIFY, implement_graph
from cuttlefish.harness.loop import user_message
from cuttlefish.harness.prompts import (
    IMPLEMENT_SYSTEM,
    SPECIFY_SYSTEM,
    RunBrief,
    implement_task,
    specify_task,
    system_blocks,
)
from cuttlefish.harness.sandbox import SandboxBackend, StageSandbox
from cuttlefish.harness.specify import specify_graph
from cuttlefish.harness.stage import (
    AcceptanceTestRun,
    Outcome,
    StageContext,
    StageState,
    thread_id,
)
from cuttlefish.harness.tools import ToolLimits
from cuttlefish.lifecycle.queue import claim_next
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import AGENT_STATES, Actor, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.sandbox import FrozenTest, WorkingCopy, WorkingCopyError, WritePolicy
from cuttlefish.sandbox.git import git
from cuttlefish.tracing import get_tracer, record_step
from cuttlefish.worker.reverify import run_reverify

__all__ = [
    "DECIDING_STATES",
    "FAILED_REASON",
    "IMPLEMENT",
    "NEEDS_OWNER_REASON",
    "SPECIFY",
    "StageSpec",
    "WorkerDeps",
    "agent_step",
    "frozen_test",
    "run_brief",
    "run_number",
]

logger = logging.getLogger(__name__)

# What the requester reads when a stage ends this way (spec 7.4a, section 8). The owner
# also gets the technical summary, in an owner-only event.
NEEDS_OWNER_REASON = "The fix needs the app's developer. They have been told what is blocking it."
FAILED_REASON = (
    "We couldn't fix this automatically. The app's developer has the details and can try again."
)

# Where a person decides on a verified change (7.7); a move into *Queued* from one of
# these is a rejection, whose reason is the comment.
DECIDING_STATES = frozenset({State.PREVIEW_READY, State.EXPIRED_NO_RESPONSE})
# The owner-visible event recording a verified change's size (7.7, interface H).
CHANGE_SIZE_EVENT = "change_size"

type Graph = CompiledStateGraph[StageState, StageContext, StageState, StageState]


@dataclass(frozen=True)
class WorkerDeps:
    """What the worker's loops share. Built once by `run_worker()`."""

    sessions: async_sessionmaker[AsyncSession]
    gateway: ModelGateway
    backend: SandboxBackend
    checkpointer: BaseCheckpointSaver[str]
    settings: Settings
    stop: asyncio.Event  # set on shutdown: the current stage stops before its next node


@dataclass(frozen=True)
class StageSpec:
    name: str  # in thread IDs and model_calls.stage
    state: State  # the state a claimed ticket enters
    states: frozenset[State]  # the states the ticket is in while the stage runs
    policy: WritePolicy
    graph: Callable[[BaseCheckpointSaver[str]], Graph]


SPECIFY = StageSpec(
    specify.STAGE,
    State.SPECIFYING,
    frozenset({State.SPECIFYING}),
    WritePolicy.SPECIFY,
    specify_graph,
)
IMPLEMENT = StageSpec(
    implement.STAGE,
    State.IMPLEMENTING,
    frozenset({State.IMPLEMENTING, State.VERIFYING}),
    WritePolicy.IMPLEMENT,
    implement_graph,
)


async def agent_step(deps: WorkerDeps) -> bool:
    """Do one stage run, or part of one if it is paused or cancelled. Returns False when
    there was nothing to do (paused, idle, or a stage this milestone doesn't run)."""
    async with deps.sessions() as session, session.begin():
        if (await load_owner_settings(session)).paused:
            return False
        ticket = await session.scalar(
            select(Ticket).where(Ticket.state.in_(AGENT_STATES)).order_by(Ticket.id).limit(1)
        )
        if ticket is None:
            ticket = await claim_next(session)
    if ticket is None:
        return False
    match ticket.state:
        case State.SPECIFYING:
            await run_stage(deps, ticket.id, SPECIFY)
        case State.IMPLEMENTING | State.VERIFYING:
            await run_stage(deps, ticket.id, IMPLEMENT)
        case State.RE_VERIFYING:
            await run_reverify(deps, ticket.id)
        case _:
            logger.warning("Ticket %s is %s; this worker doesn't run it", ticket.id, ticket.state)
            return False
    return True


async def run_number(session: AsyncSession, ticket_id: int, spec: StageSpec) -> int:
    """How many times the ticket has entered the stage, counting this run (4.2). A
    return from *Verifying* is the same Implement run, not a new one."""
    query = select(func.count()).where(
        TicketTransition.ticket_id == ticket_id, TicketTransition.to_state == spec.state
    )
    if spec is IMPLEMENT:
        query = query.where(TicketTransition.from_state.is_distinct_from(State.VERIFYING))
    return max(1, await session.scalar(query) or 0)


async def run_stage(deps: WorkerDeps, ticket_id: int, spec: StageSpec) -> None:
    async with deps.sessions() as session:
        ticket = await session.get_one(Ticket, ticket_id)
        run = await run_number(session, ticket_id, spec)
        owner = await load_owner_settings(session)
        frozen = await frozen_test(session, ticket_id) if spec is IMPLEMENT else None
        brief = await run_brief(session, ticket_id)
        if spec is SPECIFY and brief.rejection_comment:
            previous = await frozen_test(session, ticket_id)  # the one that got it wrong
            if previous is not None:
                brief = replace(brief, previous_test=(previous.path, previous.content))
    if spec is IMPLEMENT and frozen is None:
        raise RuntimeError(f"Ticket {ticket_id} is implementing without a frozen test")

    attributes = {
        "cuttlefish.ticket_id": ticket_id,
        "cuttlefish.stage": spec.name,
        "cuttlefish.run": run,
    }
    # An empty context: the run is always the root of a new trace (interface D).
    with get_tracer().start_as_current_span(
        f"stage {spec.name}", context=Context(), attributes=attributes
    ):
        await _run_stage(deps, ticket, spec, run, owner.attempt_limit, frozen, brief)


async def _run_stage(
    deps: WorkerDeps,
    ticket: Ticket,
    spec: StageSpec,
    run: int,
    attempt_limit: int,
    frozen: FrozenTest | None,
    brief: RunBrief,
) -> None:
    ticket_id = ticket.id
    graph = spec.graph(deps.checkpointer)
    config = checkpoint_config(thread_id(ticket_id, spec.name, run))
    copy = await _working_copy(deps, ticket)
    snapshot = await graph.aget_state(config)
    resumed = cast(StageState | None, snapshot.values or None)
    if resumed is not None:
        logger.info(
            "Ticket %s: resuming %s run %s at commit %s",
            ticket_id, spec.name, run, resumed["commit"][:12],
        )  # fmt: skip
        await copy.reset_to(resumed["commit"])  # files back to the checkpoint's (4.3)
        start = None
    else:
        start = await _start(spec, ticket, copy, frozen, brief)

    tree = await git("ls-tree", "-r", "-z", "--name-only", copy.base_commit, cwd=copy.path)
    files = [name for name in tree.split("\0") if name]
    context = StageContext(
        ticket_id=ticket_id,
        gateway=deps.gateway,
        sessions=deps.sessions,
        backend=deps.backend,
        copy=copy,
        sandbox=None,  # started by `_drive` for the nodes that need it
        system=system_blocks(
            SPECIFY_SYSTEM if spec is SPECIFY else IMPLEMENT_SYSTEM,
            await copy.config(),
            files,
            limit=deps.settings.repo_overview_files,
        ),
        limits=ToolLimits(
            output_chars=deps.settings.tool_output_limit_chars,
            command_timeout_s=deps.settings.tool_command_timeout_s,
        ),
        turn_limit=deps.settings.loop_turn_limit,
        specify_try_limit=deps.settings.specify_try_limit,
        attempt_limit=attempt_limit,
        frozen_test=frozen,
        effort=deps.settings.stage_effort,
    )
    async with _StageSandbox(deps.backend, copy, spec.policy) as sandbox:
        await _drive(deps, graph, config, context, start, spec, sandbox)


class _StageSandbox:
    """The stage's sandbox, started when a node needs it and stopped before `verify`.

    Verify starts its own read-only sandboxes on the working copy and cleans its ignored
    files first; the stage's sandbox must not be running then, as its node_modules volume
    is mounted inside the working copy. The loop reopens it afterwards.
    """

    def __init__(self, backend: SandboxBackend, copy: WorkingCopy, policy: WritePolicy) -> None:
        self._backend = backend
        self._copy = copy
        self._policy = policy
        self._stack: AsyncExitStack | None = None
        self._sandbox: StageSandbox | None = None

    async def __aenter__(self) -> _StageSandbox:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()

    async def start(self) -> StageSandbox:
        if self._sandbox is None:
            stack = AsyncExitStack()
            self._sandbox = await stack.enter_async_context(
                self._backend.start_sandbox(self._copy, self._policy)
            )
            self._stack = stack
        return self._sandbox

    async def stop(self) -> None:
        stack, self._stack, self._sandbox = self._stack, None, None
        if stack is not None:
            await stack.aclose()


async def _drive(
    deps: WorkerDeps,
    graph: Graph,
    config: RunnableConfig,
    context: StageContext,
    start: StageState | None,
    spec: StageSpec,
    sandbox: _StageSandbox,
) -> None:
    """Run the graph one node at a time, with the checks and transitions between nodes."""
    ticket_id = context.ticket_id
    if start is not None:
        await _step(graph, start, config, context)  # the first checkpoint, before any node
    snapshot = await graph.aget_state(config)
    values = cast(StageState, snapshot.values)
    if (
        await _state(deps, ticket_id) is State.VERIFYING
        and not values.get("outcome")
        and tuple(snapshot.next) != (VERIFY,)
    ):
        # Verify finished before a restart, but its transition wasn't made.
        await _after_verify(deps, ticket_id, values)

    while snapshot.next:
        node = snapshot.next[0]
        if await _should_stop(deps, ticket_id, spec):
            logger.info("Ticket %s: stopping before %s", ticket_id, node)
            return
        if node == VERIFY:
            await sandbox.stop()
            if await _state(deps, ticket_id) is State.IMPLEMENTING:
                await _move(deps, ticket_id, State.VERIFYING, "Verifying the change")
            step_context = replace(context, sandbox=None)
        else:
            step_context = replace(context, sandbox=await sandbox.start())
        await _step(graph, None, config, step_context)
        snapshot = await graph.aget_state(config)
        values = cast(StageState, snapshot.values)
        if node == VERIFY and not values.get("outcome"):
            await _after_verify(deps, ticket_id, values)

    outcome = values.get("outcome")
    if outcome is None:
        raise RuntimeError(f"Ticket {ticket_id}: the {spec.name} graph ended without an outcome")
    await _apply(deps, ticket_id, spec, outcome, values, context.copy)


async def _step(
    graph: Graph, state: StageState | None, config: RunnableConfig, context: StageContext
) -> None:
    """Run until just before the next node (or to the end). With `interrupt_before` on
    every node, each call runs at most one."""
    async for _ in graph.astream(state, config, context=context, interrupt_before="*"):
        pass


async def _should_stop(deps: WorkerDeps, ticket_id: int, spec: StageSpec) -> bool:
    if deps.stop.is_set():
        return True
    async with deps.sessions() as session:
        paused = (await load_owner_settings(session)).paused
        state = await session.scalar(select(Ticket.state).where(Ticket.id == ticket_id))
    return paused or state not in spec.states


async def _state(deps: WorkerDeps, ticket_id: int) -> State | None:
    async with deps.sessions() as session:
        return await session.scalar(select(Ticket.state).where(Ticket.id == ticket_id))


async def _move(deps: WorkerDeps, ticket_id: int, to_state: State, reason: str) -> None:
    async with deps.sessions() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        await transition(session, ticket, to_state, reason, Actor.SYSTEM)


async def _after_verify(deps: WorkerDeps, ticket_id: int, values: StageState) -> None:
    """A failed verify with attempts left: back to Implementing, counting the attempt."""
    result = values.get("last_verify") or {}
    failed = [str(check["name"]) for check in result.get("checks", []) if not check["passed"]]
    if result.get("protected_paths_changed"):
        failed.append("protected paths changed")
    await _move(deps, ticket_id, State.IMPLEMENTING, f"Verification failed: {', '.join(failed)}")


async def _apply(
    deps: WorkerDeps,
    ticket_id: int,
    spec: StageSpec,
    outcome: Outcome,
    values: StageState,
    copy: WorkingCopy,
) -> None:
    """Turn the run's outcome into one transition (ADR-0004).

    The move's reason is shown to the requester. For *Needs owner* and *Failed* it is a
    plain sentence (spec 7.4a, section 8), and the technical summary goes into an
    owner-only event in the same transaction: `needs_owner`, with the accepted evidence,
    or `stage_failed`, with what was tried. A verified change's size goes into an
    owner-only `change_size` event with the move to *Preview ready* (7.7).
    """
    size = await _measure(copy) if outcome["kind"] == "verified" else None
    async with deps.sessions() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        if ticket.state not in spec.states:
            logger.info("Ticket %s left %s before its outcome was applied", ticket_id, spec.name)
            return
        reason = outcome["summary"]
        owner_event: tuple[str, dict[str, Any]] | None = None
        match outcome["kind"]:
            case "test_fails_on_original":
                await _save_tests(session, ticket, values.get("tested", []), freeze_last=True)
                to_state = State.IMPLEMENTING
            case "no_failing_test":
                await _save_tests(session, ticket, values.get("tested", []), freeze_last=False)
                to_state = State.NEEDS_MORE_INFO
            case "needs_owner":
                to_state, reason = State.NEEDS_OWNER, NEEDS_OWNER_REASON
                owner_event = ("needs_owner", dict(outcome.get("evidence", {})))
            case "verified":
                to_state = State.PREVIEW_READY
            case "attempts_exhausted" | "out_of_budget" | "model_stopped":
                to_state, reason = State.FAILED, FAILED_REASON
                details = {"stage": spec.name, "outcome": outcome["kind"]}
                owner_event = ("stage_failed", {**details, **outcome.get("detail", {})})
        await transition(session, ticket, to_state, reason, Actor.SYSTEM)
        if owner_event is not None:
            kind, data = owner_event
            with record_step(session, ticket_id, kind, outcome["summary"], Visibility.OWNER, data):
                pass
        if size is not None:
            await _record_size(session, ticket_id, *size)


async def _measure(copy: WorkingCopy) -> tuple[str, ChangeSize]:
    """The verified commit (interface I: the working copy's `HEAD`) and its change's
    size from the base commit, without the acceptance tests folder."""
    head = await copy.head()
    rules = (await copy.config()).rules
    size = await change_size(copy.path, copy.base_commit, head, exclude=rules.acceptance_tests_dir)
    return head, size


async def _record_size(session: AsyncSession, ticket_id: int, head: str, size: ChangeSize) -> None:
    owner = await load_owner_settings(session)
    large = is_large(size, owner)
    message = f"The change touches {size.files} files and {size.lines} lines" + (
        f", more than the {owner.large_change_files} files or {owner.large_change_lines} "
        "lines that count as large: review it carefully"
        if large
        else ""
    )
    data = {
        "commit": head,
        "files_changed": size.files,
        "lines_changed": size.lines,
        "large": large,
        "large_change_files": owner.large_change_files,
        "large_change_lines": owner.large_change_lines,
    }
    with record_step(session, ticket_id, CHANGE_SIZE_EVENT, message, Visibility.OWNER, data):
        pass


async def _save_tests(
    session: AsyncSession, ticket: Ticket, tested: list[AcceptanceTestRun], *, freeze_last: bool
) -> None:
    """Every acceptance test this Specify run ran on the original, the last one frozen
    when the stage succeeded. In the caller's transaction, with the transition."""
    if not tested:
        return
    if freeze_last:
        await session.execute(
            update(AcceptanceTest)
            .where(AcceptanceTest.ticket_id == ticket.id, AcceptanceTest.frozen)
            .values(frozen=False)
        )
    latest = await session.scalar(
        select(func.max(AcceptanceTest.version)).where(AcceptanceTest.ticket_id == ticket.id)
    )
    for offset, run in enumerate(tested, start=1):
        session.add(
            AcceptanceTest(
                ticket_id=ticket.id,
                version=(latest or 0) + offset,
                path=run["path"],
                content=run["content"],
                sha256=run["sha256"],
                base_commit=ticket.base_commit or "",
                failed_on_original=run["failed_on_original"],
                frozen=freeze_last and offset == len(tested),
            )
        )
    await session.flush()


async def run_brief(session: AsyncSession, ticket_id: int) -> RunBrief:
    """Why the run starting now is running (PLAN.md interface A'), from the ticket's
    latest move into *Queued*, by who made it:

    - from *Preview ready* or *Expired, no response*: a rejection, whoever made it; the
      reason is the comment (data), and the owner's note given when settling a flagged
      comment comes with it;
    - from *Queued*: the owner switched a rejection's route (7.7); the reason is the
      owner's note, and the rejection before it still applies;
    - from *Re-verifying*, by the system: why re-verifying the approved change failed;
    - by the owner from anywhere else (retry, send back, override triage): their note.
    """
    moves = (
        await session.scalars(
            select(TicketTransition)
            .where(
                TicketTransition.ticket_id == ticket_id, TicketTransition.to_state == State.QUEUED
            )
            .order_by(TicketTransition.id.desc())
        )
    ).all()
    notes: list[str] = []
    for move in moves:
        if move.from_state is State.QUEUED:  # an override, on top of the rejection below
            notes.insert(0, move.reason)
            continue
        if move.from_state in DECIDING_STATES:
            settled = await session.scalar(
                select(Rejection.owner_note)
                .where(Rejection.ticket_id == ticket_id, Rejection.route.is_not(None))
                .order_by(Rejection.id.desc())
                .limit(1)
            )
            if settled:
                notes.insert(0, settled)
            return RunBrief(owner_note=_joined(notes), rejection_comment=move.reason.strip())
        if move.from_state is State.RE_VERIFYING and move.actor is Actor.SYSTEM:
            return RunBrief(owner_note=_joined(notes), reverify_failure=move.reason.strip())
        if move.actor is Actor.OWNER:
            notes.insert(0, move.reason)
        break
    return RunBrief(owner_note=_joined(notes))


def _joined(notes: list[str]) -> str | None:
    return "\n\n".join(note.strip() for note in notes if note.strip()) or None


async def frozen_test(session: AsyncSession, ticket_id: int) -> FrozenTest | None:
    row = await session.scalar(
        select(AcceptanceTest).where(AcceptanceTest.ticket_id == ticket_id, AcceptanceTest.frozen)
    )
    return FrozenTest(row.path, row.content, row.sha256) if row else None


async def _working_copy(deps: WorkerDeps, ticket: Ticket) -> WorkingCopy:
    """The ticket's working copy, created on its first Specify run."""
    if ticket.base_commit is not None:
        return await deps.backend.open_working_copy(ticket.id)
    try:  # created before a crash, but the base commit wasn't recorded
        copy = await deps.backend.open_working_copy(ticket.id)
    except WorkingCopyError:
        source = deps.settings.target_app_source
        if source is None:
            raise RuntimeError("CUTTLEFISH_TARGET_APP_SOURCE is not set") from None
        copy = await deps.backend.create_working_copy(
            ticket.id, source, deps.settings.target_app_commit
        )
    async with deps.sessions() as session, session.begin():
        await session.execute(
            update(Ticket).where(Ticket.id == ticket.id).values(base_commit=copy.base_commit)
        )
    ticket.base_commit = copy.base_commit
    return copy


async def _start(
    spec: StageSpec,
    ticket: Ticket,
    copy: WorkingCopy,
    frozen: FrozenTest | None,
    brief: RunBrief,
) -> StageState:
    """A fresh run's first state. Specify starts from the base commit, Implement from
    the working copy as Specify left it (with the test in it)."""
    if spec is SPECIFY:
        await copy.reset_to(copy.base_commit)
        rules = (await copy.config()).rules
        task = specify_task(ticket.intake, rules.acceptance_tests_dir, brief)
        return StageState(
            ticket_id=ticket.id, messages=[user_message(task)], commit=copy.base_commit
        )
    if frozen is None:
        raise RuntimeError(f"Ticket {ticket.id} has no frozen acceptance test")
    task = implement_task(ticket.intake, frozen.path, frozen.content, brief)
    return StageState(
        ticket_id=ticket.id,
        messages=[user_message(task)],
        commit=await copy.head(),
        attempts=ticket.attempts,
    )
