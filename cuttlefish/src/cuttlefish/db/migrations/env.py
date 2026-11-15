"""Alembic environment.

Migrations run on a plain (sync) engine. The app is async, but psycopg 3 serves both
from the same `postgresql+psycopg://` URL, and a sync engine keeps migrations simple
to run from tests and scripts that already have an event loop.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, create_engine, pool

from cuttlefish.config import get_settings
from cuttlefish.db.base import include_in_migrations

# Imported from models, not base, so that every model is registered on the metadata.
from cuttlefish.db.models import Base

config = context.config
if config.config_file_name is not None:
    # Keep loggers set up by the caller (pytest, the app) working.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

database_url = config.get_main_option("sqlalchemy.url") or get_settings().database_url


def configure(*, connection: Connection | None = None, literal_binds: bool = False) -> None:
    context.configure(
        url=None if connection else database_url,
        connection=connection,
        literal_binds=literal_binds,
        target_metadata=Base.metadata,
        include_object=include_in_migrations,
        compare_type=True,
        compare_server_default=True,
    )


def run_migrations_offline() -> None:
    """Write the SQL to stdout instead of running it (`alembic upgrade head --sql`)."""
    configure(literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
