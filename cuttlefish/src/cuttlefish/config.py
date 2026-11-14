"""Settings loaded from the environment (and an optional `.env` file).

Every variable has the `CUTTLEFISH_` prefix, for example `CUTTLEFISH_DATABASE_URL`.
Owner configuration such as limits and the pause flag lives in the database
(`settings` table), not here: this is only how the process starts.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CUTTLEFISH_", env_file=".env", extra="ignore")

    # Matches deploy/compose.dev.yml. The `postgresql+psycopg` scheme selects psycopg 3,
    # which SQLAlchemy uses for both its async and sync engines.
    database_url: str = "postgresql+psycopg://cuttlefish:cuttlefish@localhost:5432/cuttlefish"


def get_settings() -> Settings:
    return Settings()
