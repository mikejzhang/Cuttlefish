"""Shared fixtures.

Database tests run against a real Postgres (deploy/compose.dev.yml locally, a service
container in CI). The test session creates its own database next to the one in
CUTTLEFISH_DATABASE_URL, named `<name>_test` (`<name>_test_gw0` and so on for each
pytest-xdist worker), migrates it to head and drops it at the end. Each test that asks
for `session_factory` or `db_session` starts with empty tables, apart from the default
settings row. Tests commit for real, because
`transition()` and the queue's concurrency depend on real transactions, so cleanup is
by truncation rather than rollback.

Tests that don't use these fixtures don't need Postgres.

Settings come from the environment only: `cuttlefish/.env` is ignored, apart from its
database URL (tests/environment.py).
"""

import os
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager

import pytest
import pytest_asyncio
from alembic import command
from sqlalchemy import URL, make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from cuttlefish.config import get_settings
from cuttlefish.db import create_engine, create_session_factory
from cuttlefish.db.models import Base
from tests.database import alembic_config, temporary_database
from tests.environment import isolate_settings

isolate_settings()  # before any test module builds settings

# The quarantine marker (tests/quarantine.py), and pytester to test it.
pytest_plugins = ["tests.quarantine", "pytester"]


def _test_database_name(suffix: str) -> str:
    name = f"{make_url(get_settings().database_url).database}_{suffix}"
    # Under pytest-xdist each worker process (gw0, gw1, ...) gets its own databases, so
    # workers never drop or truncate each other's.
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    return f"{name}_{worker}" if worker else name


@pytest_asyncio.fixture(scope="session")
async def database_url() -> AsyncIterator[URL]:
    """The session's test database, migrated to head."""
    async with temporary_database(_test_database_name("test")) as url:
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest_asyncio.fixture(scope="session")
async def engine(database_url: URL) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_url.render_as_string(hide_password=False))
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """A session factory over empty tables. Use it to open several sessions in one test.

    The settings row that the migrations create is put back with its defaults.
    """
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        await connection.execute(text("INSERT INTO settings DEFAULT VALUES"))
    return create_session_factory(engine)


@pytest_asyncio.fixture
async def db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """One session over empty tables."""
    async with session_factory() as session:
        yield session


@pytest.fixture
def scratch_database() -> Callable[[str], AbstractAsyncContextManager[URL]]:
    """Make a throwaway, unmigrated database, for tests of the migrations themselves."""

    def make(suffix: str) -> AbstractAsyncContextManager[URL]:
        return temporary_database(_test_database_name(suffix))

    return make
