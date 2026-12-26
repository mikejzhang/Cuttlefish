"""Live updates: one Postgres listener per API process, fanned out to open streams.

A trigger calls `pg_notify('cuttlefish_ticket', <ticket id>)` whenever a timeline event
or a model call is inserted (migration 6a9df6781686). The listener holds one connection
running `LISTEN cuttlefish_ticket` and wakes every stream following that ticket:

    with listener.subscribe(ticket_id) as wake:
        while True:
            wake.clear()
            ...  # read what's new and send it
            await wake.wait()

A notification only says "something changed"; each stream reads the database itself.
So a lost notification can't lose an event, only delay it: when the connection drops,
the listener reconnects and wakes every stream, which then reads what it missed.
"""

import asyncio
import contextlib
import logging
from collections import defaultdict
from collections.abc import Generator

import psycopg
from sqlalchemy.engine import URL

logger = logging.getLogger(__name__)

CHANNEL = "cuttlefish_ticket"


def conninfo(url: URL) -> str:
    """A libpq connection string for SQLAlchemy's `postgresql+psycopg://` URL."""
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


class TicketListener:
    def __init__(self, conninfo: str, *, retry_s: float = 1.0, max_retry_s: float = 30.0) -> None:
        self._conninfo = conninfo
        self._retry_s = retry_s
        self._max_retry_s = max_retry_s
        self._subscribers: defaultdict[int, set[asyncio.Event]] = defaultdict(set)
        self._listening = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self, *, timeout_s: float = 10.0) -> None:
        """Start listening. Returns once `LISTEN` is in place, so nothing committed after
        it returns is missed; or after `timeout_s` if Postgres can't be reached, with the
        listener still retrying (streams catch up when it connects)."""
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="ticket-listener")
        try:
            async with asyncio.timeout(timeout_s):
                await self._listening.wait()
        except TimeoutError:
            logger.warning("Live updates aren't connected yet; still trying")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None
        self._listening.clear()

    @contextlib.contextmanager
    def subscribe(self, ticket_id: int) -> Generator[asyncio.Event]:
        """An event set whenever the ticket may have changed. Starts set, so the first
        read happens at once."""
        wake = asyncio.Event()
        wake.set()
        self._subscribers[ticket_id].add(wake)
        try:
            yield wake
        finally:
            subscribers = self._subscribers[ticket_id]
            subscribers.discard(wake)
            if not subscribers:
                del self._subscribers[ticket_id]

    async def _run(self) -> None:
        delay = self._retry_s
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    self._conninfo, autocommit=True
                ) as connection:
                    await connection.execute(f"LISTEN {CHANNEL}")
                    self._listening.set()
                    delay = self._retry_s
                    self._wake_all()  # anything committed while not listening
                    async for notify in connection.notifies():
                        self._wake(notify.payload)
            except psycopg.Error:
                logger.warning(
                    "Lost the live-update connection; retrying in %.0f s", delay, exc_info=True
                )
            self._listening.clear()
            self._wake_all()
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._max_retry_s)

    def _wake(self, payload: str) -> None:
        try:
            ticket_id = int(payload)
        except ValueError:
            logger.warning("Ignoring a %s notification with payload %r", CHANNEL, payload)
            return
        for wake in self._subscribers.get(ticket_id, ()):
            wake.set()

    def _wake_all(self) -> None:
        for subscribers in self._subscribers.values():
            for wake in subscribers:
                wake.set()
