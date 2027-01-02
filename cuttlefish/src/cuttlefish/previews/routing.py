"""How visitors reach a preview through Traefik (ARCHITECTURE.md 6, ADR-0006).

Each preview container carries Docker labels that tell Traefik to route its address to
it, and to ask the API about every request first (forward auth). The labels name this
API's address, so worktrees side by side, each with its own API, share one Traefik.
"""

import re

from cuttlefish.config import Settings
from cuttlefish.previews.names import database_slug

ENTRY_POINT = "web"  # deploy/traefik/traefik.yml
AUTH_ENDPOINT = "/api/previews/auth"
APP_PORT = 3000  # where the app listens inside its container


def public_url(address: str, settings: Settings) -> str:
    """The preview's address as a visitor's browser reaches it."""
    port = f":{settings.preview_public_port}" if settings.preview_public_port else ""
    return f"{settings.preview_scheme}://{address}{port}"


def portal_url(settings: Settings) -> str:
    return (settings.portal_url or f"http://localhost:{settings.api_port}").rstrip("/")


def auth_url(settings: Settings) -> str:
    """Where Traefik, in its container, asks the API about a preview request."""
    base = settings.preview_auth_url or f"http://host.docker.internal:{settings.api_port}"
    return base.rstrip("/") + AUTH_ENDPOINT


def ticket_from_address(host: str, settings: Settings) -> int | None:
    """The ticket whose preview is at `host` (a Host header, perhaps with a port), or
    None if `host` is not one of this installation's preview addresses."""
    suffix = re.escape(f".{database_slug(settings)}.{settings.preview_domain}")
    found = re.fullmatch(rf"preview-([0-9]+){suffix}(?::[0-9]+)?", host.strip().lower())
    return int(found.group(1)) if found else None


def traefik_labels(name: str, address: str, settings: Settings) -> dict[str, str]:
    """Labels that route `address` to the container `name`, behind forward auth."""
    router = f"traefik.http.routers.{name}"
    return {
        "traefik.enable": "true",
        "traefik.docker.network": settings.preview_network,
        f"{router}.rule": f"Host(`{address}`)",
        f"{router}.entrypoints": ENTRY_POINT,
        f"{router}.middlewares": f"{name}-auth",
        f"{router}.service": name,
        f"traefik.http.middlewares.{name}-auth.forwardauth.address": auth_url(settings),
        f"traefik.http.services.{name}.loadbalancer.server.port": str(APP_PORT),
    }
