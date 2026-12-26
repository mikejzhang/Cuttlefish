"""The tiers in eval/config.yml, the eval environment and the command's refusals."""

from pathlib import Path

import click
import pytest
from typer.testing import CliRunner

from cuttlefish.config import Settings
from cuttlefish.evaluation.__main__ import app
from cuttlefish.evaluation.config import load_config, tier_bugs
from cuttlefish.evaluation.database import eval_environment, reset_workspaces
from cuttlefish.evaluation.material import MaterialError, load_material


def test_the_real_tiers_load_and_cover_their_bugs_within_the_cap() -> None:
    config = load_config()
    material = load_material()

    smoke, full = config.tier("smoke"), config.tier("full")
    assert smoke.model == "anthropic:claude-sonnet-5-5"
    assert smoke.repeats == 1
    assert len(tier_bugs(material, smoke)) == 5
    assert full.repeats == 3
    assert full.control
    assert tier_bugs(material, full) == material.bug_ids
    # The smoke cap covers every bug, its control and the triage set at their limits, so
    # a smoke run is never cut short by its own cap.
    worst_case = (
        len(tier_bugs(material, smoke))
        * (smoke.ticket_spend_limit_usd + smoke.control_spend_limit_usd)
        + len(material.triage) * smoke.triage_spend_limit_usd
    )
    assert worst_case <= smoke.spend_cap_usd


def test_a_tier_can_be_narrowed_to_named_bugs() -> None:
    material = load_material()
    smoke = load_config().tier("smoke")

    assert tier_bugs(material, smoke, ["list-hides-in-progress"]) == ("list-hides-in-progress",)
    with pytest.raises(KeyError, match="no planted bug 'nope'"):
        tier_bugs(material, smoke, ["nope"])


def test_an_unknown_tier_names_the_known_ones() -> None:
    with pytest.raises(KeyError, match="no tier 'huge'; known: smoke, full"):
        load_config().tier("huge")


@pytest.mark.parametrize(
    ("model", "problem"),
    [("claude-sonnet-5-5", "anthropic:<model id>"), ("anthropic:gpt-9", "gpt-9")],
)
def test_a_tier_needs_a_priced_claude_model(tmp_path: Path, model: str, problem: str) -> None:
    (tmp_path / "config.yml").write_text(
        f"""tiers:
  smoke:
    model: {model}
    bugs: smoke
    repeats: 1
    control: true
    triage: true
    ticket_spend_limit_usd: 2
    control_spend_limit_usd: 0.5
    triage_spend_limit_usd: 0.1
    spend_cap_usd: 15
    run_timeout_minutes: 45
"""
    )

    with pytest.raises(MaterialError, match=r"config\.yml") as caught:
        load_config(tmp_path)
    assert problem in str(caught.value)


def test_the_eval_environment_has_its_own_database_and_workspaces(tmp_path: Path) -> None:
    """Each run gets its own workspaces folder, so a path is never reused (Docker
    Desktop can fail to mount a reused one)."""
    base = Settings(database_url="postgresql+psycopg://u:p@localhost:5432/cuttlefish_eval_wt")

    env = eval_environment(base, "anthropic:claude-sonnet-5-5", "run-1")

    assert env["CUTTLEFISH_DATABASE_URL"].endswith("/cuttlefish_eval_wt_eval")
    assert env["CUTTLEFISH_WORKSPACES_DIR"].endswith("workspaces/cuttlefish_eval_wt_eval/run-1")
    assert env["CUTTLEFISH_MODEL"] == "anthropic:claude-sonnet-5-5"

    pinned = Settings(workspaces_dir=tmp_path / "ws")
    assert eval_environment(pinned, "anthropic:claude-sonnet-5-5", "run-2")[
        "CUTTLEFISH_WORKSPACES_DIR"
    ] == str(tmp_path / "ws_eval" / "run-2")


def test_the_command_refuses_an_unknown_tier_before_doing_anything() -> None:
    result = CliRunner().invoke(app, ["--tier", "huge"])

    assert result.exit_code == 2
    assert "no tier 'huge'" in result.output


def test_the_command_without_a_tier_shows_its_help() -> None:
    result = CliRunner().invoke(app, [])

    assert result.exit_code in (0, 2)
    # Rich colours the help where it detects CI (GITHUB_ACTIONS), splitting "--tier".
    assert "--tier" in click.unstyle(result.output)


def test_resetting_the_workspaces_empties_the_folder_but_keeps_it(tmp_path: Path) -> None:
    """Docker Desktop can lose sight of a folder deleted and made again, so the
    workspaces folder itself must survive a reset."""
    folder = tmp_path / "ws_eval"
    (folder / "old-run" / "ticket-15").mkdir(parents=True)
    (folder / "stray.txt").write_text("x")
    inode = folder.stat().st_ino

    reset_workspaces(folder)

    assert list(folder.iterdir()) == []
    assert folder.stat().st_ino == inode
    reset_workspaces(tmp_path / "new")  # a folder that doesn't exist yet is made
    assert (tmp_path / "new").is_dir()
