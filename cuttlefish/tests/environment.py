"""Keep the developer's `cuttlefish/.env` out of the tests.

Settings normally read `.env` as well as the environment. In tests that would let a
local value change a test's result: `CUTTLEFISH_COOKIE_SECURE=false`, set for local http,
used to break a sign-in test that passes in CI. So tests read settings from the
environment only.

The one exception is the database URL. Worktrees side by side set their own database
name in `.env` (CLAUDE.md), and the tests' databases are named after it, so two
worktrees' tests never share one. It is copied into the environment, unless the
environment already sets it.
"""

import os
from pathlib import Path

from dotenv import dotenv_values

from cuttlefish.config import Settings

PROJECT = Path(__file__).parents[1]  # cuttlefish/, where `.env` lives
DATABASE_URL = "CUTTLEFISH_DATABASE_URL"


def isolate_settings(env_file: Path = PROJECT / ".env") -> None:
    """Make every `Settings()` ignore `.env`, apart from its database URL.

    Call it before anything builds settings: from the root conftest, and at the start
    of any process a test starts.
    """
    Settings.model_config["env_file"] = None
    if DATABASE_URL not in os.environ and env_file.is_file():
        url = dotenv_values(env_file).get(DATABASE_URL)
        if url:
            os.environ[DATABASE_URL] = url
