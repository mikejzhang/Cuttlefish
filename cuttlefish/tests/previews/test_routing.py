"""How Traefik routes to a preview, from its labels (ARCHITECTURE.md 6)."""

import pytest

from cuttlefish.config import Settings
from cuttlefish.previews.routing import (
    auth_url,
    portal_url,
    public_url,
    ticket_from_address,
    traefik_labels,
)
from cuttlefish.previews.tokens import InvalidPass, PassKind, PreviewPass, sign_pass, verify_pass

DATABASE = "postgresql+psycopg://cuttlefish:cuttlefish@localhost:5432/cuttlefish_previews"


def settings(**overrides: object) -> Settings:
    return Settings(database_url=DATABASE, **overrides)  # pyright: ignore[reportArgumentType]


def test_labels_route_the_address_behind_forward_auth() -> None:
    labels = traefik_labels(
        "box", "preview-4.cuttlefish-previews.localhost", settings(api_port=8001)
    )
    assert labels["traefik.enable"] == "true"
    assert labels["traefik.docker.network"] == "cuttlefish-previews"
    assert (
        labels["traefik.http.routers.box.rule"] == "Host(`preview-4.cuttlefish-previews.localhost`)"
    )
    assert labels["traefik.http.routers.box.middlewares"] == "box-auth"
    # Each worktree's previews ask their own API.
    assert labels["traefik.http.middlewares.box-auth.forwardauth.address"] == (
        "http://host.docker.internal:8001/api/previews/auth"
    )
    assert labels["traefik.http.services.box.loadbalancer.server.port"] == "3000"


def test_addresses_as_visitors_reach_them() -> None:
    assert public_url("preview-1.x.localhost", settings()) == "http://preview-1.x.localhost:8080"
    production = settings(preview_scheme="https", preview_public_port=None)
    assert public_url("preview-1.example.org", production) == "https://preview-1.example.org"


def test_configured_addresses_win() -> None:
    configured = settings(
        preview_auth_url="http://api:8000/", portal_url="https://cuttlefish.example.org/"
    )
    assert auth_url(configured) == "http://api:8000/api/previews/auth"
    assert portal_url(configured) == "https://cuttlefish.example.org"
    assert portal_url(settings(api_port=8001)) == "http://localhost:8001"


@pytest.mark.parametrize(
    ("host", "ticket"),
    [
        ("preview-42.cuttlefish-previews.localhost", 42),
        ("PREVIEW-42.cuttlefish-previews.localhost:8080", 42),
        ("preview-42.cuttlefish-harness.localhost", None),  # another worktree's
        ("preview-42.cuttlefish-previews.localhost.evil.example", None),
        ("preview-x.cuttlefish-previews.localhost", None),
        ("cuttlefish-previews.localhost", None),
    ],
)
def test_the_ticket_is_read_from_the_address(host: str, ticket: int | None) -> None:
    assert ticket_from_address(host, settings()) == ticket


def test_a_pass_round_trips_and_expires() -> None:
    grant = PreviewPass(ticket_id=1, preview_id=2, host="h", user_id=3, expires=1_000)
    token = sign_pass(grant, PassKind.LINK, b"k" * 32, now=940)
    assert verify_pass(token, PassKind.LINK, b"k" * 32, now=1_000) == grant
    with pytest.raises(InvalidPass, match="expired"):
        verify_pass(token, PassKind.LINK, b"k" * 32, now=1_031)
    with pytest.raises(InvalidPass):
        verify_pass(token, PassKind.COOKIE, b"k" * 32, now=1_000)
