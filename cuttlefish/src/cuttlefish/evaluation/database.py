"""The evaluation's own database and workspaces (PLAN.md 3.5: never development tickets).

The eval database is `<database name>_eval` on the same server. Each run starts it
afresh: dropped, created and migrated to head, with its workspaces folder emptied, so
runs are reproducible and ticket ids never meet an old run's working copies. The last
run's tickets stay there to inspect until the next run.

Docker Desktop's file sharing can keep a stale view of a folder that was deleted and
made again: mounting anything under it then fails ("bind source path does not exist")
although it is there, for tens of minutes. So the workspaces folder is emptied, never
deleted, and each run's working copies go in a new folder named after the run, since
ticket ids start again from the same numbers each run: no path Docker has seen is
reused.
"""

import asyncio
import shutil
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings
from cuttlefish.db import create_engine
from cuttlefish.db.models import OwnerSettings

ALEMBIC_INI = Path(__file__).resolve().parents[3] / "alembic.ini"
SUFFIX = "_eval"


def eval_database_url(database_url: str) -> str:
    """The eval database next to `database_url`'s, named `<name>_eval`."""
    url = make_url(database_url)
    return url.set(database=f"{url.database}{SUFFIX}").render_as_string(hide_password=False)


async def reset_database(database_url: str) -> None:
    """Drop and recreate the database, then migrate it to head."""
    url = make_url(database_url)
    if not url.database:
        raise ValueError("the eval database URL names no database")
    admin = create_engine(url.set(database="postgres").render_as_string(hide_password=False))
    admin = admin.execution_options(isolation_level="AUTOCOMMIT")
    quoted = admin.dialect.identifier_preparer.quote(url.database)
    try:
        async with admin.connect() as connection:
            await connection.execute(text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
            await connection.execute(text(f"CREATE DATABASE {quoted}"))
    finally:
        await admin.dispose()
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    await asyncio.to_thread(command.upgrade, config, "head")


def eval_environment(base: Settings, model: str, run_id: str) -> dict[str, str]:
    """The environment variables that point a process at the evaluation: its database,
    its own workspaces (a folder for this run) and its model. The sandbox code reads
    `get_settings()`, so the process itself must be pointed there, not only the runner's
    settings."""
    database_url = eval_database_url(base.database_url)
    if base.workspaces_dir is not None:
        workspaces = base.workspaces_dir.with_name(f"{base.workspaces_dir.name}{SUFFIX}")
    else:
        workspaces = Settings(
            database_url=database_url, workspaces_dir=None
        ).resolved_workspaces_dir()
    return {
        "CUTTLEFISH_DATABASE_URL": database_url,
        "CUTTLEFISH_WORKSPACES_DIR": str(workspaces / run_id),
        "CUTTLEFISH_MODEL": model,
    }


def reset_workspaces(folder: Path) -> None:
    """Empty `folder`, keeping the folder itself (see the module's docstring)."""
    folder.mkdir(parents=True, exist_ok=True)
    for child in folder.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


async def configure(
    sessions: async_sessionmaker[AsyncSession],
    *,
    ticket_spend_limit_usd: Decimal | None = None,
    paused: bool | None = None,
) -> None:
    """Set the eval database's owner settings (7.9) for the run."""
    values: dict[str, object] = {}
    if ticket_spend_limit_usd is not None:
        values["ticket_spend_limit_usd"] = ticket_spend_limit_usd
    if paused is not None:
        values["paused"] = paused
    if values:
        async with sessions() as session, session.begin():
            await session.execute(update(OwnerSettings).where(OwnerSettings.id == 1).values(values))
