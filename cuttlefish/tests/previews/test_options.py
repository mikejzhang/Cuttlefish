"""How a preview container is set up, and how its state is read, without Docker (spec 7.6,
ARCHITECTURE.md 6). The Docker tests check the same things on a real container."""

import os
from pathlib import Path
from typing import Any

import pytest

from cuttlefish.config import Settings
from cuttlefish.previews import APP_PORT, PREVIEW_LABEL, PreviewHealth, PreviewState, SeedData
from cuttlefish.previews.container import FOLDER_LABEL, container_options, health_from_state
from cuttlefish.sandbox.container import RUN_ID, RUN_LABEL
from cuttlefish.target_app import parse_target_app_config
from tests.sandbox.conftest import STANDIN_CONFIG

CONFIG = parse_target_app_config(STANDIN_CONFIG.read_text(), "stand-in")


class OtherData:
    name = "other"

    def command(self, config: object) -> str:
        return "make-data"


def options(settings: Settings | None = None, data: Any = None) -> dict[str, Any]:
    return container_options(
        name="cuttlefish-preview-x-1-abcdef",
        ticket_id=1,
        address="preview-1.cuttlefish.localhost",
        commit="c" * 40,
        folder=Path("/work/ticket-1/previews/x"),
        config=CONFIG,
        data=data or SeedData(),
        lifetime_s=3600,
        settings=settings or Settings(),
    )


def test_it_builds_prepares_the_data_then_starts_the_app() -> None:
    command = options()["command"]
    assert command[:5] == ["timeout", "-k", "10", "3600", "sh"]
    assert command[-1] == "pnpm build && pnpm db:reset && exec pnpm start"


def test_the_data_source_is_swappable() -> None:
    assert options(data=OtherData())["command"][-1] == "pnpm build && make-data && exec pnpm start"


def test_the_app_is_a_preview_and_gets_nothing_else_from_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "do-not-leak")
    assert options()["environment"] == {"PORT": str(APP_PORT), "CUTTLEFISH_PREVIEW": "1"}


def test_it_joins_only_the_preview_network() -> None:
    result = options(Settings(preview_network="previews-here"))
    assert result["network"] == "previews-here"
    assert "network_mode" not in result
    assert "ports" not in result  # reached through Traefik only


def test_it_is_locked_down() -> None:
    result = options()
    assert result["read_only"] is True
    assert result["cap_drop"] == ["ALL"]
    assert result["security_opt"] == ["no-new-privileges"]
    assert result["user"] == f"{os.getuid()}:{os.getgid()}"
    assert result["mem_limit"] == Settings().preview_memory
    assert result["pids_limit"] == Settings().preview_pids
    assert result["nano_cpus"] == int(Settings().preview_cpus * 1e9)


def test_the_health_check_asks_the_apps_health_path() -> None:
    check = options()["healthcheck"]
    assert check["test"][:3] == ["CMD", "node", "-e"]
    assert f'"http://127.0.0.1:{APP_PORT}/api/health"' in check["test"][3]
    assert check["start_period"] == Settings().preview_start_timeout_s * 1_000_000_000


def test_labels_say_whose_it_is_and_where_its_files_are() -> None:
    labels = options()["labels"]
    assert labels[PREVIEW_LABEL] == "1"
    assert labels[RUN_LABEL] == RUN_ID
    assert labels[FOLDER_LABEL] == "/work/ticket-1/previews/x"
    assert "cuttlefish.sandbox" not in labels  # sandbox clean-up leaves previews alone


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"Status": "created"}, PreviewHealth(PreviewState.STARTING)),
        (
            {"Status": "running", "Health": {"Status": "starting"}},
            PreviewHealth(PreviewState.STARTING),
        ),
        ({"Status": "running", "Health": {"Status": "healthy"}}, PreviewHealth(PreviewState.READY)),
        (
            {"Status": "running", "Health": {"Status": "unhealthy"}},
            PreviewHealth(PreviewState.UNHEALTHY),
        ),
        ({"Status": "exited", "ExitCode": 1}, PreviewHealth(PreviewState.EXITED, 1)),
        ({"Status": "dead"}, PreviewHealth(PreviewState.EXITED, None)),
    ],
)
def test_reading_the_container_state(state: dict[str, Any], expected: PreviewHealth) -> None:
    assert health_from_state(state) == expected
