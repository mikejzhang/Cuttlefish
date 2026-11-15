"""Reading the owner's settings row (7.9) for the lifecycle."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db.models import OwnerSettings
from cuttlefish.lifecycle.rules import Limits


async def load_owner_settings(session: AsyncSession) -> OwnerSettings:
    """The single settings row, created by the migrations."""
    settings = await session.scalar(select(OwnerSettings).where(OwnerSettings.id == 1))
    if settings is None:
        raise RuntimeError("The settings row is missing; run the migrations")
    return settings


def limits_from(settings: OwnerSettings) -> Limits:
    return Limits(
        attempts=settings.attempt_limit,
        rejections=settings.rejection_limit,
        resubmissions=settings.resubmission_limit,
    )
