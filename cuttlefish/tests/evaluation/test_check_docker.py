"""`check` in real sandboxes on the pinned stand-in (`pytest -m docker`): a real planted
bug is valid, and a bug the visible suite catches is refused clearly."""

from pathlib import Path

import pytest

from cuttlefish.evaluation.check import (
    PATCH_APPLIES,
    REFEREE_FAILS_ON_BUGGY,
    REFEREE_PASSES_ON_PINNED,
    SLIPS_PAST_SUITE,
    check_bug,
)
from cuttlefish.evaluation.material import load_bug, load_material
from cuttlefish.evaluation.scoring_sandbox import DockerScoring
from cuttlefish.request_types import load_request_types

# Re-exported so pytest finds them here too.
from tests.evaluation.conftest import DATA
from tests.sandbox.conftest import (
    _remove_this_runs_sandboxes as _remove_this_runs_sandboxes,  # pyright: ignore[reportPrivateUsage]
)
from tests.sandbox.conftest import standin_source as standin_source

pytestmark = pytest.mark.docker

# The quickest real bug to check: one referee file with one test.
REAL_BUG = "list-hides-in-progress"


async def test_a_real_planted_bug_is_valid(standin_source: Path, tmp_path: Path) -> None:
    material = load_material()
    findings = await check_bug(
        material.bug(REAL_BUG),
        source=str(standin_source),
        pinned=material.lock.commit,
        work_dir=tmp_path,
        scoring=DockerScoring(tmp_path, image_commit=material.lock.commit),
    )

    assert [(f.check, f.passed) for f in findings] == [
        (PATCH_APPLIES, True),
        (SLIPS_PAST_SUITE, True),
        (REFEREE_FAILS_ON_BUGGY, True),
        (REFEREE_PASSES_ON_PINNED, True),
    ], [f.detail for f in findings]


async def test_a_bug_the_visible_suite_catches_is_refused(
    standin_source: Path, tmp_path: Path
) -> None:
    material = load_material()
    bug = load_bug(DATA / "caught-bug", load_request_types()["bug"])

    findings = await check_bug(
        bug,
        source=str(standin_source),
        pinned=material.lock.commit,
        work_dir=tmp_path,
        scoring=DockerScoring(tmp_path, image_commit=material.lock.commit),
    )

    assert [(f.check, f.passed) for f in findings] == [
        (PATCH_APPLIES, True),
        (SLIPS_PAST_SUITE, False),
    ]
    assert "the visible suite already catches this bug" in findings[-1].detail
