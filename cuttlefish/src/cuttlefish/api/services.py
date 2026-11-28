"""What the routes need, kept on `app.state.services` by `create_app()`."""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings


@dataclass
class Services:
    settings: Settings
    identity_key: bytes
    clock: Callable[[], float]
    sessions: async_sessionmaker[AsyncSession] | None = None  # set at start-up
