"""The preview loop (spec 7.6 and 7.9, PLAN.md task 4.2): a preview for each verified
commit, at most 3 at once, expiry, recreation only on request, and the stop when the
ticket moves on. It carries on while the pipeline is paused."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings
from cuttlefish.db.models import (
    OwnerSettings,
    Preview,
    PreviewStatus,
    PreviewStopReason,
    Ticket,
    TimelineEvent,
    Visibility,
)
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.previews import PreviewState
from cuttlefish.worker.previews import PreviewDeps, preview_step
from tests.lifecycle.helpers import TO_PREVIEW_READY, new_ticket, walk
from tests.previews.fakes import FakePreviewBackend

START = datetime(2027, 1, 1, 12, tzinfo=UTC)
DATABASE = "postgresql+psycopg://cuttlefish:cuttlefish@localhost:5432/cuttlefish_loop"


class FakeClock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def backend() -> FakePreviewBackend:
    return FakePreviewBackend()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def deps(
    session_factory: async_sessionmaker[AsyncSession], backend: FakePreviewBackend, clock: FakeClock
) -> PreviewDeps:
    settings = Settings(database_url=DATABASE, preview_start_timeout_s=600)
    return PreviewDeps(session_factory, backend, settings, clock)


async def verified_ticket(
    sessions: async_sessionmaker[AsyncSession], backend: FakePreviewBackend, commit: str = "a" * 40
) -> int:
    """A ticket in *Preview ready* whose working copy is at `commit`."""
    async with sessions() as session, session.begin():
        ticket = await walk(session, await new_ticket(session), TO_PREVIEW_READY)
    backend.commits[ticket.id] = commit
    return ticket.id


async def move(
    sessions: async_sessionmaker[AsyncSession],
    ticket_id: int,
    to: State,
    actor: Actor,
    queued_for: Stage | None = None,
) -> None:
    async with sessions() as session, session.begin():
        ticket = await session.get(Ticket, ticket_id)
        assert ticket is not None
        await transition(session, ticket, to, "test", actor, queued_for=queued_for)


async def previews_of(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> list[Preview]:
    async with sessions() as session:
        return list(
            await session.scalars(
                select(Preview).where(Preview.ticket_id == ticket_id).order_by(Preview.id)
            )
        )


async def events(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> list[TimelineEvent]:
    async with sessions() as session:
        return list(
            await session.scalars(
                select(TimelineEvent)
                .where(TimelineEvent.ticket_id == ticket_id, TimelineEvent.kind.like("preview_%"))
                .order_by(TimelineEvent.id)
            )
        )


async def ready(deps: PreviewDeps, backend: FakePreviewBackend, ticket_id: int) -> str:
    """Run the loop until the ticket's preview is running; returns its container."""
    await preview_step(deps)
    name = backend.last(ticket_id)
    backend.set(name, PreviewState.READY)
    await preview_step(deps)
    return name


async def test_a_verified_ticket_gets_a_preview_of_its_commit(
    deps: PreviewDeps, backend: FakePreviewBackend, clock: FakeClock
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend, "b" * 40)

    assert await preview_step(deps) is True
    [started] = backend.started
    assert (started.ticket_id, started.commit) == (ticket_id, "b" * 40)
    [preview] = await previews_of(deps.sessions, ticket_id)
    assert preview.status is PreviewStatus.STARTING
    assert preview.container == started.name
    assert preview.address == f"preview-{ticket_id}.cuttlefish-loop.localhost"

    clock.advance(minutes=1)
    backend.set(started.name, PreviewState.READY)
    await preview_step(deps)

    [preview] = await previews_of(deps.sessions, ticket_id)
    assert preview.status is PreviewStatus.RUNNING
    assert preview.ready_at == clock.now
    assert preview.expires_at == clock.now + timedelta(hours=72)  # the owner's default


async def test_the_requester_is_told_when_it_is_ready_and_when_it_expires(
    deps: PreviewDeps, backend: FakePreviewBackend
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend)
    await ready(deps, backend, ticket_id)

    found = await events(deps.sessions, ticket_id)
    assert [e.kind for e in found] == ["preview_starting", "preview_ready"]
    assert all(e.visibility is Visibility.REQUESTER for e in found)
    assert (
        found[1].message == "The preview is ready. It stays open until 4 January 2027 at 12:00 UTC."
    )
    assert found[1].data["url"] == f"http://preview-{ticket_id}.cuttlefish-loop.localhost:8080"


async def test_a_quiet_round_changes_nothing(
    deps: PreviewDeps, backend: FakePreviewBackend
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend)
    await ready(deps, backend, ticket_id)
    assert await preview_step(deps) is False
    assert len(backend.started) == 1


async def test_the_container_lives_a_little_longer_than_the_preview(
    deps: PreviewDeps, backend: FakePreviewBackend
) -> None:
    await verified_ticket(deps.sessions, backend)
    await preview_step(deps)
    # 72 hours, the 10-minute start-up allowance and an hour's margin: a backstop if the
    # worker never stops it.
    assert backend.started[0].lifetime_s == 72 * 3600 + 600 + 3600


async def test_previews_expire_after_the_owners_setting(
    deps: PreviewDeps, backend: FakePreviewBackend, clock: FakeClock
) -> None:
    async with deps.sessions() as session, session.begin():
        await session.execute(update(OwnerSettings).values(preview_expiry_hours=2))
    ticket_id = await verified_ticket(deps.sessions, backend)
    name = await ready(deps, backend, ticket_id)

    clock.advance(hours=1, minutes=59)
    assert await preview_step(deps) is False
    clock.advance(minutes=1)
    assert await preview_step(deps) is True

    [preview] = await previews_of(deps.sessions, ticket_id)
    assert preview.status is PreviewStatus.STOPPED
    assert preview.stop_reason is PreviewStopReason.EXPIRED
    assert name in backend.stopped
    assert (await events(deps.sessions, ticket_id))[-1].message == (
        "The preview expired. It can be started again from this page."
    )
    # An expired preview isn't started again by itself.
    await preview_step(deps)
    assert len(backend.started) == 1


async def test_a_stopped_preview_starts_again_only_when_asked(
    deps: PreviewDeps, backend: FakePreviewBackend, clock: FakeClock
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend)
    await ready(deps, backend, ticket_id)
    clock.advance(hours=72)
    await preview_step(deps)
    assert len(backend.started) == 1

    async with deps.sessions() as session, session.begin():  # as the API does
        session.add(
            Preview(ticket_id=ticket_id, status=PreviewStatus.REQUESTED, address="requested")
        )
    await preview_step(deps)

    assert len(backend.started) == 2
    old, new = await previews_of(deps.sessions, ticket_id)
    assert old.status is PreviewStatus.STOPPED
    assert new.status is PreviewStatus.STARTING
    assert new.commit == backend.commits[ticket_id]


async def test_at_most_three_run_and_a_fourth_stops_the_oldest(
    deps: PreviewDeps, backend: FakePreviewBackend, clock: FakeClock
) -> None:
    tickets: list[int] = []
    for _ in range(3):
        tickets.append(await verified_ticket(deps.sessions, backend))
        await ready(deps, backend, tickets[-1])
        clock.advance(minutes=5)
    oldest = backend.last(tickets[0])

    fourth = await verified_ticket(deps.sessions, backend)
    await preview_step(deps)

    assert oldest in backend.stopped
    assert len(backend.running()) == 3
    [first] = await previews_of(deps.sessions, tickets[0])
    assert first.stop_reason is PreviewStopReason.LIMIT
    assert (await previews_of(deps.sessions, fourth))[0].status is PreviewStatus.STARTING
    # The stopped one waits to be asked for; it doesn't push another out.
    await preview_step(deps)
    assert len(backend.started) == 4


async def test_the_limit_is_a_setting(
    session_factory: async_sessionmaker[AsyncSession], backend: FakePreviewBackend, clock: FakeClock
) -> None:
    deps = PreviewDeps(
        session_factory, backend, Settings(database_url=DATABASE, preview_limit=1), clock
    )
    first = await verified_ticket(deps.sessions, backend)
    await preview_step(deps)
    await verified_ticket(deps.sessions, backend)
    await preview_step(deps)
    assert backend.running() == {backend.started[1].name}
    assert (await previews_of(deps.sessions, first))[0].stop_reason is PreviewStopReason.LIMIT


@pytest.mark.parametrize("to", [State.QUEUED, State.CANCELLED, State.EXPIRED_NO_RESPONSE])
async def test_it_stops_when_the_ticket_moves_on(
    deps: PreviewDeps, backend: FakePreviewBackend, to: State
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend)
    name = await ready(deps, backend, ticket_id)

    match to:
        case State.QUEUED:  # approved, waiting to be re-verified
            await move(deps.sessions, ticket_id, to, Actor.REQUESTER, Stage.RE_VERIFY)
        case State.CANCELLED:
            await move(deps.sessions, ticket_id, to, Actor.OWNER)
        case _:  # no decision in 7 days
            await move(deps.sessions, ticket_id, to, Actor.SYSTEM)
    await preview_step(deps)

    [preview] = await previews_of(deps.sessions, ticket_id)
    if to is State.EXPIRED_NO_RESPONSE:  # still waiting on a decision: it keeps running
        assert preview.status is PreviewStatus.RUNNING
        assert name not in backend.stopped
    else:
        assert preview.stop_reason is PreviewStopReason.MOVED_ON
        assert name in backend.stopped


async def test_a_new_verified_commit_replaces_the_preview(
    deps: PreviewDeps, backend: FakePreviewBackend
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend, "a" * 40)
    old = await ready(deps, backend, ticket_id)

    backend.commits[ticket_id] = "c" * 40  # rejected, fixed again and verified
    await preview_step(deps)

    assert old in backend.stopped
    first, second = await previews_of(deps.sessions, ticket_id)
    assert first.stop_reason is PreviewStopReason.SUPERSEDED
    assert (second.commit, second.status) == ("c" * 40, PreviewStatus.STARTING)


@pytest.mark.parametrize(
    ("state", "exit_code", "reason"),
    [
        (PreviewState.EXITED, 1, "It stopped with exit code 1 before it was ready."),
        (PreviewState.UNHEALTHY, None, "It stopped answering its health check."),
        (PreviewState.MISSING, None, "Its container disappeared."),
    ],
)
async def test_a_preview_that_fails_to_start_is_failed_with_its_log(
    deps: PreviewDeps,
    backend: FakePreviewBackend,
    state: PreviewState,
    exit_code: int | None,
    reason: str,
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend)
    await preview_step(deps)
    name = backend.last(ticket_id)
    if state is PreviewState.MISSING:
        backend.containers.pop(name)
    else:
        backend.set(name, state, exit_code)

    await preview_step(deps)

    [preview] = await previews_of(deps.sessions, ticket_id)
    assert preview.status is PreviewStatus.FAILED
    assert preview.error is not None
    assert preview.error.startswith(reason)
    assert name not in backend.running()
    event = (await events(deps.sessions, ticket_id))[-1]
    assert event.message == "The preview couldn't start. It can be tried again from this page."
    assert event.data["reason"] == reason  # details for the owner
    # Not retried by itself.
    await preview_step(deps)
    assert len(backend.started) == 1


async def test_a_preview_that_takes_too_long_fails(
    deps: PreviewDeps, backend: FakePreviewBackend, clock: FakeClock
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend)
    await preview_step(deps)
    clock.advance(minutes=10)
    assert await preview_step(deps) is False  # still within the allowance
    clock.advance(seconds=1)
    await preview_step(deps)

    [preview] = await previews_of(deps.sessions, ticket_id)
    assert preview.status is PreviewStatus.FAILED
    assert preview.error is not None
    assert preview.error.startswith("It wasn't ready within 10 minutes.")


async def test_a_preview_that_cannot_be_started_is_failed(
    deps: PreviewDeps, backend: FakePreviewBackend
) -> None:
    backend.start_error = RuntimeError("no Docker network")
    ticket_id = await verified_ticket(deps.sessions, backend)
    await preview_step(deps)
    [preview] = await previews_of(deps.sessions, ticket_id)
    assert preview.status is PreviewStatus.FAILED
    assert preview.error == "It couldn't be started: no Docker network"
    assert preview.container in backend.stopped  # nothing left behind


async def test_a_running_preview_whose_container_is_gone_is_lost(
    deps: PreviewDeps, backend: FakePreviewBackend
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend)
    name = await ready(deps, backend, ticket_id)
    backend.containers.pop(name)  # removed by hand, or Docker restarted
    await preview_step(deps)
    [preview] = await previews_of(deps.sessions, ticket_id)
    assert preview.stop_reason is PreviewStopReason.LOST


async def test_a_ticket_without_a_working_copy_gets_no_preview(
    deps: PreviewDeps, backend: FakePreviewBackend
) -> None:
    ticket_id = await verified_ticket(deps.sessions, backend)
    del backend.commits[ticket_id]
    assert await preview_step(deps) is False
    assert backend.started == []


async def test_it_carries_on_while_the_pipeline_is_paused(
    deps: PreviewDeps, backend: FakePreviewBackend, clock: FakeClock
) -> None:
    async with deps.sessions() as session, session.begin():
        await session.execute(update(OwnerSettings).values(paused=True))
    ticket_id = await verified_ticket(deps.sessions, backend)
    await ready(deps, backend, ticket_id)
    clock.advance(hours=72)
    await preview_step(deps)
    [preview] = await previews_of(deps.sessions, ticket_id)
    assert preview.stop_reason is PreviewStopReason.EXPIRED
