from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, Column, Connection, Index, Integer, MetaData, Table, text
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.db import create_engine
from cuttlefish.db.base import include_in_migrations
from cuttlefish.db.models import Base
from tests.database import alembic_config


def head_revision(database_url: URL) -> str | None:
    return ScriptDirectory.from_config(alembic_config(database_url)).get_current_head()


async def current_revision(database_url: URL) -> str | None:
    engine = create_engine(database_url.render_as_string(hide_password=False))
    try:
        async with engine.connect() as connection:

            def read(sync_connection: Connection) -> str | None:
                return MigrationContext.configure(sync_connection).get_current_revision()

            return await connection.run_sync(read)
    finally:
        await engine.dispose()


async def test_session_can_query(db_session: AsyncSession) -> None:
    assert await db_session.scalar(text("SELECT 1")) == 1


async def test_test_database_is_at_head(database_url: URL) -> None:
    assert await current_revision(database_url) == head_revision(database_url)


async def test_models_match_migrations(db_session: AsyncSession) -> None:
    """Autogenerate finds nothing to do, so no model change is missing a migration."""
    connection = await db_session.connection()

    def diff(sync_connection: Connection) -> list[object]:
        context = MigrationContext.configure(
            sync_connection,
            opts={"include_object": include_in_migrations, "compare_type": True},
        )
        return list(compare_metadata(context, Base.metadata))

    assert await connection.run_sync(diff) == []


async def test_migrations_build_the_schema_from_empty_and_back(
    scratch_database: Callable[[str], AbstractAsyncContextManager[URL]],
) -> None:
    async with scratch_database("migrations_test") as url:
        config = alembic_config(url)
        assert await current_revision(url) is None

        command.upgrade(config, "head")
        assert await current_revision(url) == head_revision(url)

        command.downgrade(config, "base")
        assert await current_revision(url) is None

        command.upgrade(config, "head")
        assert await current_revision(url) == head_revision(url)


def test_langgraph_tables_are_left_out_of_migrations() -> None:
    metadata = MetaData()
    checkpoints = Table("checkpoints", metadata, Column("id", Integer, primary_key=True))
    tickets = Table("tickets", metadata, Column("id", Integer, primary_key=True))
    checkpoint_index = Index("ix_checkpoints_id", checkpoints.c.id)
    ticket_index = Index("ix_tickets_id", tickets.c.id)

    assert not include_in_migrations(checkpoints, "checkpoints", "table", True, None)
    assert not include_in_migrations(checkpoint_index, "ix_checkpoints_id", "index", True, None)
    assert include_in_migrations(tickets, "tickets", "table", False, None)
    assert include_in_migrations(ticket_index, "ix_tickets_id", "index", False, None)
