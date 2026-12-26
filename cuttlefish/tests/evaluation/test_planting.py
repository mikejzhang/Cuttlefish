"""Planting a bug in a fresh clone of the pinned commit."""

from pathlib import Path

import pytest

from cuttlefish.evaluation.material import Bug
from cuttlefish.evaluation.planting import PlantError, plant
from tests.evaluation.conftest import BUGGY, CORRECT, ToyApp, git, make_bug


async def test_planting_commits_the_bug_on_the_pinned_commit(
    toy_app: ToyApp, toy_bug: Bug, tmp_path: Path
) -> None:
    planted = await plant(str(toy_app.repo), toy_app.commit, toy_bug, tmp_path / "run")

    assert planted.pinned == toy_app.commit
    assert planted.buggy != planted.pinned
    assert git(planted.path, "rev-parse", f"{planted.buggy}^") == planted.pinned
    assert (planted.path / "status.txt").read_text() == BUGGY
    assert git(planted.path, "show", f"{planted.pinned}:status.txt") + "\n" == CORRECT
    assert git(planted.path, "status", "--porcelain") == ""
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
