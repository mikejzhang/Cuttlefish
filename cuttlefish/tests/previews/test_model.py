"""The `previews` table keeps one active preview per ticket and consistent rows
(spec 7.6)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db.models import Preview, PreviewStatus, PreviewStopReason
from tests.lifecycle.helpers import new_ticket

NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)


def running(ticket_id: int) -> Preview:
    return Preview(
        ticket_id=ticket_id,
        status=PreviewStatus.RUNNING,
        address=f"preview-{ticket_id}.cuttlefish.localhost",
        commit="c" * 40,
        container=f"cuttlefish-preview-{ticket_id}",
        started_at=NOW,
        ready_at=NOW,
        expires_at=NOW + timedelta(hours=72),
    )


async def test_a_ticket_has_at_most_one_active_preview(db_session: AsyncSession) -> None:
    ticket = await new_ticket(db_session)
    db_session.add(running(ticket.id))
    await db_session.flush()
    db_session.add(Preview(ticket_id=ticket.id, status=PreviewStatus.REQUESTED, address="a"))
    with pytest.raises(IntegrityError, match="uq_previews_active"):
        await db_session.flush()


async def test_stopped_previews_are_kept_beside_an_active_one(db_session: AsyncSession) -> None:
    ticket = await new_ticket(db_session)
    old = running(ticket.id)
    old.status, old.stop_reason, old.stopped_at = (
        PreviewStatus.STOPPED,
        PreviewStopReason.EXPIRED,
        NOW,
    )
    db_session.add_all(
        [old, Preview(ticket_id=ticket.id, status=PreviewStatus.REQUESTED, address="a")]
    )
    await db_session.flush()


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"status": PreviewStatus.STOPPED}, "stopped_has_reason"),
        ({"stop_reason": PreviewStopReason.LIMIT}, "stopped_has_reason"),
        ({"container": None}, "started_has_container"),
        ({"expires_at": None}, "running_has_expiry"),
    ],
)
async def test_rows_stay_consistent(
    db_session: AsyncSession, changes: dict[str, object], constraint: str
) -> None:
    ticket = await new_ticket(db_session)
    preview = running(ticket.id)
    for key, value in changes.items():
        setattr(preview, key, value)
    db_session.add(preview)
    with pytest.raises(IntegrityError, match=constraint):
        await db_session.flush()
