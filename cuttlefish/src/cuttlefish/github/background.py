"""The API's GitHub background task (ADR-0010, task 4.9).

Started in the API's lifespan when a GitHub App is configured. Two rounds, each on its
own interval:

- **open** (every `CUTTLEFISH_GITHUB_POLL_SECONDS`): a pull request for every *Approved*
  ticket without an open one. Skipped while the pipeline is paused: approvals made
  during a pause get their pull request once unpaused (7.9).
- **sync** (every `CUTTLEFISH_GITHUB_SYNC_SECONDS`): refresh the mirror, and check every
  open pull request, catching any webhook GitHub couldn't deliver. It carries on while
  paused, as tracking pull requests does (7.9).

A failing round is logged and tried again next time; it never stops the task.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.github.app import GitHubApp
from cuttlefish.github.mirror import refresh_mirror
from cuttlefish.github.pulls import open_pull_request, tickets_to_open
from cuttlefish.github.tracking import check_open_pull_requests
from cuttlefish.lifecycle.settings import load_owner_settings

__all__ = ["GitHubTasks"]

logger = logging.getLogger(__name__)


class GitHubTasks:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        app: GitHubApp,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.sessions = sessions
        self.app = app
        self._clock = clock
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="github")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def open_round(self) -> int:
        """Open the pull requests that are due. Returns how many it opened."""
        async with self.sessions() as session:
            if (await load_owner_settings(session)).paused:
                return 0
        opened = 0
        for ticket_id in await tickets_to_open(self.sessions):
            try:
                if await open_pull_request(self.sessions, self.app, ticket_id) is not None:
                    opened += 1
            except Exception:
                logger.exception("Couldn't open the pull request for ticket %s", ticket_id)
        return opened

    async def sync_round(self) -> int:
        """Refresh the mirror and apply pull requests closed on GitHub. Returns how many
        it applied."""
        try:
            await refresh_mirror(self.app.settings, app=self.app)
        except Exception:
            logger.exception("Couldn't refresh the mirror")
        return await check_open_pull_requests(self.sessions, self.app)

    async def _run(self) -> None:
        settings = self.app.settings
        next_sync = next_open = self._clock()
        while True:
            if self._clock() >= next_sync:
                await self._guarded(self.sync_round)
                next_sync = self._clock() + settings.github_sync_seconds
            if self._clock() >= next_open:
                await self._guarded(self.open_round)
                next_open = self._clock() + settings.github_poll_seconds
            await asyncio.sleep(max(0.05, min(next_open, next_sync) - self._clock()))

    async def _guarded(self, round_: Callable[[], Awaitable[int]]) -> None:
        try:
            await round_()
        except Exception:
            logger.exception("GitHub's %s failed", round_.__name__)
