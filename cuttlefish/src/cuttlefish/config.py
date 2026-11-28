"""Settings loaded from the environment (and an optional `.env` file).

Every variable has the `CUTTLEFISH_` prefix, for example `CUTTLEFISH_DATABASE_URL`.
Owner configuration such as limits and the pause flag lives in the database
(`settings` table), not here: this is only how the process starts.
"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CUTTLEFISH_", env_file=".env", extra="ignore")

    # Matches deploy/compose.dev.yml. The `postgresql+psycopg` scheme selects psycopg 3,
    # which SQLAlchemy uses for both its async and sync engines.
    database_url: str = "postgresql+psycopg://cuttlefish:cuttlefish@localhost:5432/cuttlefish"

    # Where each ticket's git working copy lives (ARCHITECTURE.md 4.3). Unset, it is
    # `~/.cuttlefish/workspaces/<database name>`, so worktrees side by side (each with its
    # own database, and so its own ticket IDs) never share a ticket's folder.
    workspaces_dir: Path | None = None

    @property
    def database_name(self) -> str:
        return make_url(self.database_url).database or "cuttlefish"

    def resolved_workspaces_dir(self) -> Path:
        if self.workspaces_dir is not None:
            return self.workspaces_dir
        return Path.home() / ".cuttlefish" / "workspaces" / self.database_name


def get_settings() -> Settings:
    return Settings()
