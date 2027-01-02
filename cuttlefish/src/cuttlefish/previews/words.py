"""What requesters are told about previews, in plain words (spec 7.6).

The worker writes these on the timeline and the API shows them on the ticket page, so
both say the same thing.
"""

from datetime import datetime

from cuttlefish.db.models import PreviewStopReason

STARTING = "Starting a preview of the fix. It takes a few minutes to be ready."
FAILED = "The preview couldn't start. It can be tried again from this page."
STOPPED: dict[PreviewStopReason, str] = {
    PreviewStopReason.EXPIRED: "The preview expired. It can be started again from this page.",
    PreviewStopReason.LIMIT: (
        "The preview was stopped to make room for a newer one. "
        "It can be started again from this page."
    ),
    PreviewStopReason.MOVED_ON: "The preview was stopped because the ticket moved on.",
    PreviewStopReason.SUPERSEDED: "The preview was replaced by one of the latest fix.",
    PreviewStopReason.LOST: (
        "The preview stopped unexpectedly. It can be started again from this page."
    ),
}


def ready(expires_at: datetime) -> str:
    return f"The preview is ready. It stays open until {when(expires_at)}."


def requested(name: str) -> str:
    return f"{name} asked for the preview to be started again."


def when(moment: datetime) -> str:
    """For example `4 January 2027 at 14:05 UTC`."""
    return f"{moment.day} {moment:%B %Y} at {moment:%H:%M} UTC"
