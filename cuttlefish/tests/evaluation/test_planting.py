"""Planting a bug in a fresh clone of the pinned commit."""

from pathlib import Path

import pytest

from cuttlefish.evaluation.material import Bug
from cuttlefish.evaluation.planting import PlantError, plant
from tests.evaluation.conftest import BUGGY, CORRECT, ToyApp, git, make_bug


async def test_planting_gives_the_pipeline_the_buggy_version_with_no_history(
    toy_app: ToyApp, toy_bug: Bug, tmp_path: Path
) -> None:
    """The agent's working copy is a clone of `planted.path`, `.git` included, so the
    correct version must not be reachable there in any form (#45)."""
    planted = await plant(str(toy_app.repo), toy_app.commit, toy_bug, tmp_path / "run")

    assert (planted.path / "status.txt").read_text() == BUGGY
    assert git(planted.path, "status", "--porcelain") == ""
    # One commit, no parent, a message that says nothing about the bug.
    assert git(planted.path, "rev-list", "--all") == planted.buggy
    assert git(planted.path, "log", "--format=%P|%s", planted.buggy) == "|Target app"
    assert toy_bug.id not in git(planted.path, "log", "--all", "--format=%B")
    # The correct version's commit and contents aren't in it, not even as loose objects.
    assert git(planted.path, "cat-file", "-t", planted.pinned, check=False) != "commit"
    correct_blob = git(toy_app.repo, "rev-parse", f"{toy_app.commit}:status.txt")
    assert git(planted.path, "cat-file", "-t", correct_blob, check=False) != "blob"
    assert git(planted.path, "remote") == ""

    # The correct version lives in a separate clone, for scoring and `check`.
    assert planted.pinned == toy_app.commit
    assert planted.pinned_path != planted.path
    assert git(planted.pinned_path, "show", f"{planted.pinned}:status.txt") + "\n" == CORRECT
    # The source is untouched.
    assert (toy_app.repo / "status.txt").read_text() == CORRECT


async def test_a_patch_that_does_not_apply_is_refused(toy_app: ToyApp, tmp_path: Path) -> None:
    bug = make_bug(
        tmp_path / "bugs" / "stale",
        "--- a/status.txt\n+++ b/status.txt\n@@ -1 +1 @@\n-status: fine\n+status: broken\n",
        bug_id="stale",
    )

    with pytest.raises(PlantError, match="doesn't apply"):
        await plant(str(toy_app.repo), toy_app.commit, bug, tmp_path / "run")


async def test_an_unknown_commit_is_refused(toy_bug: Bug, toy_app: ToyApp, tmp_path: Path) -> None:
    with pytest.raises(PlantError, match="could not clone"):
        await plant(str(toy_app.repo), "0" * 40, toy_bug, tmp_path / "run")
