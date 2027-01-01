"""What the routes need, kept on `app.state.services` by `create_app()`."""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api.live import TicketListener
from cuttlefish.api.redaction import Redactor
from cuttlefish.config import Settings
from cuttlefish.github.app import GitHubApp
from cuttlefish.github.background import GitHubTasks
from cuttlefish.request_types import RequestType


@dataclass
class Services:
    settings: Settings
    identity_key: bytes
    clock: Callable[[], float]
    request_types: dict[str, RequestType]
    # Set at start-up unless given: the redactor takes a moment to load spaCy's model.
    sessions: async_sessionmaker[AsyncSession] | None = None
    redactor: Redactor | None = None
    listener: TicketListener | None = None  # set at start-up
    # The GitHub App, if configured (ADR-0010), and its background task, started with
    # the app unless the caller turned it off.
    github: GitHubApp | None = None
    github_tasks: GitHubTasks | None = None
