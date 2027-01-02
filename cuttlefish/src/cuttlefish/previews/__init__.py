"""Previews: a running copy of the app for each verified change (spec 7.6,
ARCHITECTURE.md 6).

    started = await start_preview(
        ticket_id=42, copy=copy, commit=verified, data=SeedData(), lifetime_s=72 * 3600
    )
    if (await preview_health(started.container)).state is PreviewState.READY: ...
    await stop_preview(started.container)

Only the worker starts and stops previews; only it has Docker access.
"""

from cuttlefish.previews.container import (
    PREVIEW_LABEL,
    PreviewError,
    PreviewHealth,
    PreviewState,
    StartedPreview,
    list_previews,
    preview_health,
    preview_logs,
    remove_previews,
    start_preview,
    stop_preview,
)
from cuttlefish.previews.data import PreviewDataSource, SeedData
from cuttlefish.previews.names import preview_address
from cuttlefish.previews.routing import APP_PORT

__all__ = [
    "APP_PORT",
    "PREVIEW_LABEL",
    "PreviewDataSource",
    "PreviewError",
    "PreviewHealth",
    "PreviewState",
    "SeedData",
    "StartedPreview",
    "list_previews",
    "preview_address",
    "preview_health",
    "preview_logs",
    "remove_previews",
    "start_preview",
    "stop_preview",
]
