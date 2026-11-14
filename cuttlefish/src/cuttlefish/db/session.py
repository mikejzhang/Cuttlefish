"""The async engine and session factory.

Processes (API, worker) create one engine at start-up and one session per unit of
work:

    engine = create_engine(get_settings().database_url)
    sessions = create_session_factory(engine)
    async with sessions() as session, session.begin():
        ...  # committed when the block exits, rolled back on an error
"""

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def create_engine(database_url: str) -> AsyncEngine:
    return create_async_engine(database_url, pool_pre_ping=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # Objects stay usable after commit, so a ticket can be returned from a transaction.
    return async_sessionmaker(engine, expire_on_commit=False)
