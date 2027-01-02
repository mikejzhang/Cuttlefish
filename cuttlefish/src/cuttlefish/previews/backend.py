"""What the worker's preview loop needs from Docker and the working copies, as a protocol
so its tests can use a fake (tests/previews/fakes.py)."""

from typing import Protocol

from cuttlefish.previews.container import (
    PreviewHealth,
    preview_health,
    preview_logs,
    start_preview,
    stop_preview,
)
from cuttlefish.previews.data import PreviewDataSource, SeedData
from cuttlefish.sandbox.working_copy import WorkingCopyError, open_working_copy


class PreviewBackend(Protocol):
    async def verified_commit(self, ticket_id: int) -> str | None:
        """The ticket's verified commit: its working copy's HEAD while it is in *Preview
        ready* or *Expired, no response* (PLAN.md interface I). None without one."""
        ...

    async def start(self, *, name: str, ticket_id: int, commit: str, lifetime_s: int) -> None:
        """Start a preview called `name`; raises if it can't. Leaves nothing behind then."""
        ...

    async def health(self, name: str) -> PreviewHealth: ...

    async def logs(self, name: str) -> str: ...

    async def stop(self, name: str) -> None:
        """Remove the preview and its files. Nothing happens if it is already gone."""
        ...


class DockerPreviewBackend:
    """Previews in Docker, on the tickets' working copies."""

    def __init__(self, data: PreviewDataSource | None = None) -> None:
        self._data = data or SeedData()

    async def verified_commit(self, ticket_id: int) -> str | None:
        try:
            copy = await open_working_copy(ticket_id)
        except WorkingCopyError:
            return None
        return await copy.head()

    async def start(self, *, name: str, ticket_id: int, commit: str, lifetime_s: int) -> None:
        copy = await open_working_copy(ticket_id)
        await start_preview(
            ticket_id=ticket_id,
            copy=copy,
            commit=commit,
            data=self._data,
            lifetime_s=lifetime_s,
            name=name,
        )

    async def health(self, name: str) -> PreviewHealth:
        return await preview_health(name)

    async def logs(self, name: str) -> str:
        return await preview_logs(name)

    async def stop(self, name: str) -> None:
        await stop_preview(name)
