"""Live updates: the notify trigger, the listener and the ticket's event stream (3.7).

httpx's in-process `ASGITransport` gathers a whole response before returning it, so it
can't read a stream that never ends. These tests serve the app with uvicorn on a port
the system picks (so parallel runs don't collide), over plain http.
"""

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import psycopg
import pytest
import pytest_asyncio
import uvicorn
from httpx import AsyncClient, Response
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api import create_app
from cuttlefish.api.live import TicketListener, conninfo
from cuttlefish.api.redaction import Redactor
from cuttlefish.config import Settings
from cuttlefish.db.models import ModelCall, TimelineEvent, Visibility
from tests.api.conftest import OWNER_ID, Clock, sign_in
from tests.lifecycle.helpers import new_ticket

WAIT_S = 10.0


@pytest_asyncio.fixture
async def served(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    redactor: Redactor,
    clock: Clock,
) -> AsyncIterator[AsyncClient]:
    """A client for the app served by uvicorn, which runs its lifespan as in production."""
    app = create_app(
        settings.model_copy(update={"cookie_secure": False}),
        sessions=session_factory,
        redactor=redactor,
        clock=clock,
    )
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
    )
    serving = asyncio.create_task(server.serve())
    async with asyncio.timeout(WAIT_S):
        while not server.started:  # noqa: ASYNC110  (uvicorn offers no event to wait on)
            await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        async with AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            yield client
    finally:
        server.should_exit = True
        await serving


@pytest_asyncio.fixture
async def owner(served: AsyncClient) -> AsyncClient:
    assert (await sign_in(served, sub=OWNER_ID, name="Olive Owner")).status_code == 303
    return served


@pytest_asyncio.fixture
async def requester(served: AsyncClient) -> AsyncClient:
    assert (await sign_in(served, sub="requester-1", name="Rita Requester")).status_code == 303
    return served


@dataclass(frozen=True)
class Sse:
    event: str
    id: str | None
    data: Any


class Stream:
    """An open event stream, read in the background so a test can wait with a timeout."""

    def __init__(self, response: Response) -> None:
        self.response = response
        self._queue: asyncio.Queue[Sse] = asyncio.Queue()
        self._skipped: list[Sse] = []
        self._task = asyncio.create_task(self._read())

    async def next(self, event: str | None = None) -> Sse:
        """The next event, or the next of the given kind; others wait for a later call."""
        for sse in self._skipped:
            if event is None or sse.event == event:
                self._skipped.remove(sse)
                return sse
        async with asyncio.timeout(WAIT_S):
            while True:
                sse = await self._queue.get()
                if event is None or sse.event == event:
                    return sse
                self._skipped.append(sse)

    async def timeline_until(self, event_id: int) -> list[Sse]:
        """Timeline events up to and including the given id."""
        events: list[Sse] = []
        while not events or int(events[-1].id or 0) != event_id:
            events.append(await self.next("timeline"))
        return events

    async def close(self) -> None:
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task

    async def _read(self) -> None:
        fields: dict[str, str] = {}
        async for line in self.response.aiter_lines():
            if line.startswith(":"):
                continue  # a keep-alive comment
            if line:
                key, _, value = line.partition(":")
                fields[key] = value.removeprefix(" ")
                continue
            if "data" in fields:
                data = json.loads(fields["data"])
                await self._queue.put(Sse(fields.get("event", "message"), fields.get("id"), data))
            fields = {}


@contextlib.asynccontextmanager
async def open_stream(
    client: AsyncClient, ticket_id: int, headers: dict[str, str] | None = None, after: int = 0
) -> AsyncGenerator[Stream]:
    async with client.stream(
        "GET", f"/api/tickets/{ticket_id}/events", headers=headers, params={"after": after}
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        stream = Stream(response)
        try:
            yield stream
        finally:
            await stream.close()


async def _ticket(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as session, session.begin():
        return (await new_ticket(session)).id


async def _add_event(
    sessions: async_sessionmaker[AsyncSession],
    ticket_id: int,
    message: str,
    visibility: Visibility = Visibility.REQUESTER,
) -> int:
    async with sessions() as session, session.begin():
        event = TimelineEvent(
            ticket_id=ticket_id,
            kind="test_step",
            visibility=visibility,
            message=message,
            data={"secret": "owner eyes only"},
        )
        session.add(event)
        await session.flush()
        return event.id


async def test_a_new_event_reaches_an_open_stream(
    owner: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await _ticket(session_factory)
    async with open_stream(owner, ticket_id) as stream:
        received = await stream.next("timeline")  # the existing "Received" event
        assert received.data["kind"] == "state_changed"
        status = await stream.next("ticket")
        assert status.data["state"] == "received"

        event_id = await _add_event(session_factory, ticket_id, "Reading the code")

        new = await stream.next("timeline")
        assert new.id == str(event_id)
        assert new.data["message"] == "Reading the code"
        assert new.data["data"] == {"secret": "owner eyes only"}  # the owner sees data


async def test_a_requesters_stream_never_carries_owner_only_events_or_data(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await _ticket(session_factory)
    hidden_before = await _add_event(session_factory, ticket_id, "Hidden", Visibility.OWNER)
    async with open_stream(requester, ticket_id) as stream:
        hidden_after = await _add_event(session_factory, ticket_id, "Hidden", Visibility.OWNER)
        shown = await _add_event(session_factory, ticket_id, "Shown")

        events = await stream.timeline_until(shown)
        status = await stream.next("ticket")

    ids = [int(event.id or 0) for event in events]
    assert hidden_before not in ids
    assert hidden_after not in ids
    assert all(event.data["visibility"] == "requester" for event in events)
    assert all(event.data["data"] is None for event in events)
    assert status.data["cost"] is None


async def test_a_reconnect_from_last_event_id_misses_nothing(
    owner: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await _ticket(session_factory)
    first = await _add_event(session_factory, ticket_id, "Before the drop")
    async with open_stream(owner, ticket_id) as stream:
        seen = await stream.timeline_until(first)
    missed = [await _add_event(session_factory, ticket_id, f"While away {n}") for n in range(3)]

    async with open_stream(owner, ticket_id, headers={"Last-Event-ID": str(first)}) as stream:
        again = await stream.timeline_until(missed[-1])

    received = {int(event.id or 0) for event in again}
    assert set(missed) <= received
    # Anything else is a repeat the page already has, which it ignores by id.
    assert received - set(missed) <= {int(event.id or 0) for event in seen}


async def test_an_event_committed_out_of_id_order_still_arrives(
    owner: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await _ticket(session_factory)
    start = await _add_event(session_factory, ticket_id, "Start")
    async with open_stream(owner, ticket_id) as stream:
        await stream.timeline_until(start)
        async with session_factory() as slow:
            early = TimelineEvent(
                ticket_id=ticket_id, kind="test_step", visibility=Visibility.OWNER, message="Early"
            )
            slow.add(early)
            await slow.flush()  # takes the lower id, but commits last
            late_id = await _add_event(session_factory, ticket_id, "Late")
            assert late_id > early.id
            assert (await stream.next("timeline")).id == str(late_id)

            await slow.commit()

        assert (await stream.next("timeline")).id == str(early.id)


async def test_a_model_call_updates_the_owners_running_cost(
    owner: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await _ticket(session_factory)
    async with open_stream(owner, ticket_id) as stream:
        assert Decimal((await stream.next("ticket")).data["cost"]["spent_usd"]) == 0
        async with session_factory() as session, session.begin():
            session.add(
                ModelCall(
                    ticket_id=ticket_id,
                    stage="triage",
                    model="fake",
                    input_tokens=100,
                    output_tokens=10,
                    cost_usd=Decimal("0.0125"),
                    duration_ms=5,
                )
            )

        status = await stream.next("ticket")

    assert Decimal(status.data["cost"]["spent_usd"]) == Decimal("0.0125")


async def test_a_stream_can_start_after_the_events_the_page_has(
    owner: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = await _ticket(session_factory)
    old = await _add_event(session_factory, ticket_id, "Already on the page")
    async with open_stream(owner, ticket_id, after=old) as stream:
        await stream.next("ticket")
        new = await _add_event(session_factory, ticket_id, "New")
        events = await stream.timeline_until(new)
    assert all(int(e.id or 0) <= old or int(e.id or 0) == new for e in events)


async def test_the_stream_needs_sign_in_and_an_existing_ticket(
    served: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    client = served
    ticket_id = await _ticket(session_factory)
    assert (await client.get(f"/api/tickets/{ticket_id}/events")).status_code == 401
    await sign_in(client, sub="requester-1")
    assert (await client.get(f"/api/tickets/{ticket_id + 1000}/events")).status_code == 404


async def test_the_listener_reconnects_and_wakes_its_streams(
    database_url: URL, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """After losing its connection, the listener wakes every stream (to read what it
    missed) and goes on hearing new activity."""
    ticket_id = await _ticket(session_factory)
    listener = TicketListener(conninfo(database_url), retry_s=0.05)
    await listener.start()
    try:
        with listener.subscribe(ticket_id) as wake:
            wake.clear()
            async with await psycopg.AsyncConnection.connect(
                conninfo(database_url), autocommit=True
            ) as admin:
                await admin.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND query = 'LISTEN cuttlefish_ticket' "
                    "AND pid <> pg_backend_pid()"
                )
            async with asyncio.timeout(WAIT_S):
                await wake.wait()  # woken by the reconnect

            await listener.start()  # returns once listening again
            wake.clear()
            await _add_event(session_factory, ticket_id, "After the reconnect")
            async with asyncio.timeout(WAIT_S):
                await wake.wait()
    finally:
        await listener.stop()


@pytest.mark.parametrize("payload", ["not a number", ""])
async def test_the_listener_ignores_a_malformed_notification(
    database_url: URL, session_factory: async_sessionmaker[AsyncSession], payload: str
) -> None:
    ticket_id = await _ticket(session_factory)
    listener = TicketListener(conninfo(database_url))
    await listener.start()
    try:
        with listener.subscribe(ticket_id) as wake:
            wake.clear()
            async with await psycopg.AsyncConnection.connect(
                conninfo(database_url), autocommit=True
            ) as other:
                await other.execute("SELECT pg_notify('cuttlefish_ticket', %s)", (payload,))
                await other.execute("SELECT pg_notify('cuttlefish_ticket', %s)", (str(ticket_id),))
            async with asyncio.timeout(WAIT_S):
                await wake.wait()  # the good notification still arrives after the bad one
    finally:
        await listener.stop()
