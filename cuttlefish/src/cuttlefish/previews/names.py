"""Preview addresses and container names (ARCHITECTURE.md 6).

Both include the database name, so worktrees side by side, each with its own database
and so its own ticket IDs, never reach each other's previews:

    preview-42.cuttlefish-previews.localhost
"""

import re
import uuid

from cuttlefish.config import Settings

NAME_PREFIX = "cuttlefish-preview"


def database_slug(settings: Settings) -> str:
    """The database name as a host name label: lowercase letters, digits and hyphens."""
    slug = re.sub(r"[^a-z0-9]+", "-", settings.database_name.lower()).strip("-")
    return slug or "cuttlefish"


def preview_address(ticket_id: int, settings: Settings) -> str:
    """The host name of a ticket's preview. It stays the same when the preview is
    recreated, so a link to it keeps working."""
    return f"preview-{ticket_id}.{database_slug(settings)}.{settings.preview_domain}"


def container_name(ticket_id: int, settings: Settings) -> str:
    """A new, unique container name for a preview of the ticket."""
    return f"{NAME_PREFIX}-{database_slug(settings)}-{ticket_id}-{uuid.uuid4().hex[:6]}"
