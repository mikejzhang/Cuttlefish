"""Preview addresses and container names include the database name, so worktrees side by
side never reach each other's previews (PLAN.md, milestone 4)."""

import re

from cuttlefish.config import Settings
from cuttlefish.previews import preview_address
from cuttlefish.previews.names import container_name, database_slug


def settings_for(database: str, **overrides: str) -> Settings:
    url = f"postgresql+psycopg://cuttlefish:cuttlefish@localhost:5432/{database}"
    return Settings(database_url=url, **overrides)  # pyright: ignore[reportArgumentType]


def test_the_address_names_the_ticket_and_the_database() -> None:
    settings = settings_for("cuttlefish_harness")
    assert preview_address(42, settings) == "preview-42.cuttlefish-harness.localhost"


def test_the_domain_is_a_setting() -> None:
    settings = settings_for("cuttlefish", preview_domain="example.org")
    assert preview_address(7, settings) == "preview-7.cuttlefish.example.org"


def test_the_database_name_becomes_a_valid_host_name_label() -> None:
    assert database_slug(settings_for("Cuttlefish__Test_gw0")) == "cuttlefish-test-gw0"
    assert database_slug(settings_for("_weird$name_")) == "weird-name"


def test_worktrees_get_different_addresses_for_the_same_ticket() -> None:
    one = preview_address(1, settings_for("cuttlefish_harness"))
    two = preview_address(1, settings_for("cuttlefish_previews"))
    assert one != two


def test_container_names_are_unique_and_say_whose_they_are() -> None:
    settings = settings_for("cuttlefish_previews")
    first, second = container_name(3, settings), container_name(3, settings)
    assert first != second
    assert re.fullmatch(r"cuttlefish-preview-cuttlefish-previews-3-[0-9a-f]{6}", first)
