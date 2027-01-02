"""The preview loop: starting, tracking, expiring and stopping previews (spec 7.6,
ARCHITECTURE.md 6 and 10).

Each round, in this order:

1. **Stop** previews whose ticket moved on (it left *Preview ready* and *Expired, no
   response*), or whose ticket has a newer verified commit (superseded).
2. **Expire** running previews past their expiry.
3. **Track** starting previews (ready, or failed: it exited, stopped answering, or took
   too long) and running ones (lost if their container is gone or stopped answering).
4. **Start** a preview for each ticket in those two states that has none for its verified
   commit, and each preview someone asked for (`POST /api/tickets/{id}/preview`). At most
   `preview_limit` run: starting another stops the oldest. A stopped preview is started
   again only when someone asks.

It never checks the pause flag: previews carry on while the pipeline is paused (7.9).

Every change is a timeline event through `record_step()`, in plain words for the
requester, so open ticket pages refresh (PLAN.md interface L). Docker is called outside
database transactions, and a preview's row is written before its container starts, so
a crash in between leaves a row that the next round fails and cleans up, never a
container nobody knows about.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings
from cuttlefish.db.models import (
    ACTIVE_PREVIEW_STATUSES,
    Preview,
    PreviewStatus,
    PreviewStopReason,
    Ticket,
    Visibility,
)
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import State
from cuttlefish.previews import words
from cuttlefish.previews.backend import PreviewBackend
from cuttlefish.previews.container import PreviewState
from cuttlefish.previews.names import container_name, preview_address
from cuttlefish.previews.routing import public_url
from cuttlefish.tracing import record_step

__all__ = ["PREVIEW_STATES", "PreviewDeps", "preview_step"]

logger = logging.getLogger(__name__)

# The states whose verified commit gets a preview.
PREVIEW_STATES = (State.PREVIEW_READY, State.EXPIRED_NO_RESPONSE)
# Beyond its expiry and start-up time, how long a container may outlive a worker that
# never stopped it before it stops by itself.
LIFETIME_MARGIN = timedelta(hours=1)
LOG_LIMIT_CHARS = 4_000


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class PreviewDeps:
    sessions: async_sessionmaker[AsyncSession]
    backend: PreviewBackend
    settings: Settings
    clock: Callable[[], datetime] = field(default=_utc_now)


async def preview_step(deps: PreviewDeps) -> bool:
    """One round of the loop. Returns whether anything changed."""
    changed = await _stop_moved_on(deps)
    changed = await _expire(deps) or changed
    changed = await _track(deps) or changed
    return await _start_wanted(deps) or changed


async def _active(deps: PreviewDeps) -> list[tuple[Preview, State]]:
    async with deps.sessions() as session:
        rows = await session.execute(
            select(Preview, Ticket.state)
            .join(Ticket, Ticket.id == Preview.ticket_id)
            .where(Preview.status.in_(ACTIVE_PREVIEW_STATUSES))
            .order_by(Preview.id)
        )
        return [(preview, state) for preview, state in rows]


async def _stop_moved_on(deps: PreviewDeps) -> bool:
    changed = False
    for preview, state in await _active(deps):
        if state not in PREVIEW_STATES:
            await _stop(deps, preview, PreviewStopReason.MOVED_ON)
            changed = True
        elif preview.commit is not None:
            verified = await deps.backend.verified_commit(preview.ticket_id)
            if verified is not None and verified != preview.commit:
                await _stop(deps, preview, PreviewStopReason.SUPERSEDED)
                changed = True
    return changed


async def _expire(deps: PreviewDeps) -> bool:
    now = deps.clock()
    changed = False
    for preview, _ in await _active(deps):
        expires_at = preview.expires_at
        if preview.status is PreviewStatus.RUNNING and expires_at is not None and expires_at <= now:
            await _stop(deps, preview, PreviewStopReason.EXPIRED)
            changed = True
    return changed


async def _track(deps: PreviewDeps) -> bool:
    changed = False
    timeout = timedelta(seconds=deps.settings.preview_start_timeout_s)
    for preview, _ in await _active(deps):
        if preview.container is None:
            continue
        health = await deps.backend.health(preview.container)
        if preview.status is PreviewStatus.STARTING:
            if health.state is PreviewState.READY:
                await _mark_ready(deps, preview)
            elif health.state is PreviewState.STARTING:
                assert preview.started_at is not None  # noqa: S101  (a check constraint)
                if deps.clock() - preview.started_at <= timeout:
                    continue
                minutes = deps.settings.preview_start_timeout_s // 60
                await _fail(deps, preview, f"It wasn't ready within {minutes} minutes.")
            else:
                await _fail(deps, preview, _describe(health.state, health.exit_code))
            changed = True
        elif preview.status is PreviewStatus.RUNNING and health.state is not PreviewState.READY:
            await _stop(deps, preview, PreviewStopReason.LOST)
            changed = True
    return changed


async def _start_wanted(deps: PreviewDeps) -> bool:
    async with deps.sessions() as session:
        tickets = list(
            await session.scalars(
                select(Ticket.id).where(Ticket.state.in_(PREVIEW_STATES)).order_by(Ticket.id)
            )
        )
        previews = list(
            await session.scalars(select(Preview).where(Preview.ticket_id.in_(tickets)))
        )
    changed = False
    for ticket_id in tickets:
        own = [preview for preview in previews if preview.ticket_id == ticket_id]
        if any(p.status in (PreviewStatus.STARTING, PreviewStatus.RUNNING) for p in own):
            continue
        requested = next((p for p in own if p.status is PreviewStatus.REQUESTED), None)
        verified = await deps.backend.verified_commit(ticket_id)
        if verified is None:
            continue  # no working copy, so nothing to show
        if requested is None and any(p.commit == verified for p in own):
            continue  # this commit had its preview; only a request starts it again
        await _start(deps, ticket_id, verified, requested)
        changed = True
    return changed


async def _start(deps: PreviewDeps, ticket_id: int, commit: str, requested: Preview | None) -> None:
    await _make_room(deps)
    name = container_name(ticket_id, deps.settings)
    async with deps.sessions() as session, session.begin():
        owner = await load_owner_settings(session)
        lifetime = (
            timedelta(hours=owner.preview_expiry_hours)
            + timedelta(seconds=deps.settings.preview_start_timeout_s)
            + LIFETIME_MARGIN
        )
        if requested is not None:
            preview = await session.get(Preview, requested.id, with_for_update=True)
            if preview is None or preview.status is not PreviewStatus.REQUESTED:
                return  # changed since it was read
        else:
            address = preview_address(ticket_id, deps.settings)
            preview = Preview(ticket_id=ticket_id, address=address)
            session.add(preview)
        preview.status = PreviewStatus.STARTING
        preview.commit = commit
        preview.container = name
        preview.started_at = deps.clock()
        await session.flush()
        with record_step(
            session,
            ticket_id,
            "preview_starting",
            words.STARTING,
            Visibility.REQUESTER,
            {"preview": preview.id, "commit": commit, "container": name},
        ):
            pass
    try:
        await deps.backend.start(
            name=name,
            ticket_id=ticket_id,
            commit=commit,
            lifetime_s=int(lifetime.total_seconds()),
        )
    except Exception as error:
        logger.exception("Couldn't start the preview of ticket %s", ticket_id)
        await _fail(deps, preview, f"It couldn't be started: {error}", read_logs=False)


async def _make_room(deps: PreviewDeps) -> None:
    """Stop the oldest previews until one more may start (7.6)."""
    async with deps.sessions() as session:
        running = list(
            await session.scalars(
                select(Preview)
                .where(Preview.status.in_((PreviewStatus.STARTING, PreviewStatus.RUNNING)))
                .order_by(Preview.started_at, Preview.id)
            )
        )
    while len(running) >= deps.settings.preview_limit:
        await _stop(deps, running.pop(0), PreviewStopReason.LIMIT)


async def _mark_ready(deps: PreviewDeps, preview: Preview) -> None:
    now = deps.clock()
    async with deps.sessions() as session, session.begin():
        row = await session.get(Preview, preview.id, with_for_update=True)
        if row is None or row.status is not PreviewStatus.STARTING:
            return
        owner = await load_owner_settings(session)
        expires_at = now + timedelta(hours=owner.preview_expiry_hours)
        row.status = PreviewStatus.RUNNING
        row.ready_at = now
        row.expires_at = expires_at
        with record_step(
            session,
            row.ticket_id,
            "preview_ready",
            words.ready(expires_at),
            Visibility.REQUESTER,
            {
                "preview": row.id,
                "url": public_url(row.address, deps.settings),
                "expires_at": expires_at.isoformat(),
            },
        ):
            pass


async def _fail(
    deps: PreviewDeps, preview: Preview, reason: str, *, read_logs: bool = True
) -> None:
    """Mark a starting preview failed, keeping the end of its log for the owner, and
    remove its container."""
    log = ""
    if read_logs and preview.container is not None:
        log = (await deps.backend.logs(preview.container))[-LOG_LIMIT_CHARS:]
    if preview.container is not None:
        await deps.backend.stop(preview.container)
    async with deps.sessions() as session, session.begin():
        row = await session.get(Preview, preview.id, with_for_update=True)
        if row is None or row.status not in ACTIVE_PREVIEW_STATUSES:
            return
        row.status = PreviewStatus.FAILED
        row.stopped_at = deps.clock()
        row.error = f"{reason}\n\n{log}".strip()
        with record_step(
            session,
            row.ticket_id,
            "preview_failed",
            words.FAILED,
            Visibility.REQUESTER,
            {"preview": row.id, "reason": reason, "log": log},  # data: the owner only
        ):
            pass


async def _stop(deps: PreviewDeps, preview: Preview, reason: PreviewStopReason) -> None:
    """Remove the preview's container, then record why it stopped. If removing fails,
    the row stays active and the next round tries again."""
    if preview.container is not None:
        await deps.backend.stop(preview.container)
    async with deps.sessions() as session, session.begin():
        row = await session.get(Preview, preview.id, with_for_update=True)
        if row is None or row.status not in ACTIVE_PREVIEW_STATUSES:
            return
        row.status = PreviewStatus.STOPPED
        row.stop_reason = reason
        row.stopped_at = deps.clock()
        with record_step(
            session,
            row.ticket_id,
            "preview_stopped",
            words.STOPPED[reason],
            Visibility.REQUESTER,
            {"preview": row.id, "reason": reason.value},
        ):
            pass


def _describe(state: PreviewState, exit_code: int | None) -> str:
    match state:
        case PreviewState.EXITED:
            return f"It stopped with exit code {exit_code} before it was ready."
        case PreviewState.UNHEALTHY:
            return "It stopped answering its health check."
        case PreviewState.MISSING:
            return "Its container disappeared."
        case _:
            return f"It is {state}."
