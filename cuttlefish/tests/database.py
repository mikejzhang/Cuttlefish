"""Helpers for tests that create databases or run migrations."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config
from sqlalchemy import URL, make_url, text

from cuttlefish.config import get_settings
from cuttlefish.db import create_engine

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def alembic_config(database_url: URL) -> Config:
    config = Config(str(ALEMBIC_INI))
    # alembic.ini values go through configparser, which treats % as special.
    url = database_url.render_as_string(hide_password=False).replace("%", "%%")
    config.set_main_option("sqlalchemy.url", url)
    return config


@asynccontextmanager
async def temporary_database(name: str) -> AsyncGenerator[URL]:
    """Create an empty database on the configured server, and drop it afterwards."""
    server_url = make_url(get_settings().database_url)
    admin = create_engine(server_url.set(database="postgres").render_as_string(hide_password=False))
    admin = admin.execution_options(isolation_level="AUTOCOMMIT")
    quoted = admin.dialect.identifier_preparer.quote(name)
    try:
        async with admin.connect() as connection:
            await connection.execute(text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
            await connection.execute(text(f"CREATE DATABASE {quoted}"))
        yield server_url.set(database=name)
    finally:
        async with admin.connect() as connection:
            await connection.execute(text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
        await admin.dispose()
