"""`check`'s rules, against a scripted scoring backend (the real one is in
test_check_docker.py)."""

from collections.abc import Sequence
from pathlib import Path

from cuttlefish.evaluation.check import (
    PATCH_APPLIES,
    REFEREE_FAILS_ON_BUGGY,
    REFEREE_PASSES_ON_PINNED,
    REGRESSION,
    REGRESSION_PASSES_ON_PINNED,
    SLIPS_PAST_SUITE,
    CheckReport,
    check_material,
    render,
)
from cuttlefish.evaluation.material import Material
from tests.evaluation.conftest import FakeScoring, make_bug


async def run(
    material: Material,
    scoring: FakeScoring,
    tmp_path: Path,
    *,
    bug_ids: Sequence[str] = (),
    regression: bool = True,
) -> CheckReport:
    return await check_material(
        material,
        source=material.lock.repository,
        work_dir=tmp_path / "work",
        scoring=scoring,
        bug_ids=bug_ids,
        regression=regression,
    )


async def test_a_valid_bug_passes_every_check(toy_material: Material, tmp_path: Path) -> None:
    scoring = FakeScoring(toy_material.lock.commit)

    report = await run(toy_material, scoring, tmp_path)

    assert report.passed
    assert [(f.subject, f.check) for f in report.findings] == [
        ("status-says-okay", PATCH_APPLIES),
        ("status-says-okay", SLIPS_PAST_SUITE),
        ("status-says-okay", REFEREE_FAILS_ON_BUGGY),
        ("status-says-okay", REFEREE_PASSES_ON_PINNED),
        (REGRESSION, REGRESSION_PASSES_ON_PINNED),
    ]
    # Visible checks and the referee on the buggy version, the referee on the pinned one,
    # and the regression tests on the pinned one.
    assert scoring.calls == [
        ("visible", "buggy"),
        ("hidden", "buggy"),
        ("hidden", "pinned"),
        ("hidden", "pinned"),
    ]
    assert render(report).endswith("Every planted bug is valid.")


async def test_a_bug_the_visible_suite_catches_fails_clearly(
    toy_material: Material, tmp_path: Path
) -> None:
    scoring = FakeScoring(toy_material.lock.commit, visible_on_buggy=False)

    report = await run(toy_material, scoring, tmp_path, regression=False)

    assert not report.passed
    [failure] = report.failures()
    assert failure.check == SLIPS_PAST_SUITE
    assert "the visible suite already catches this bug" in failure.detail
    assert ("hidden", "buggy") not in scoring.calls  # it stops at the first failure
    text = render(report)
    assert "FAIL  status-says-okay  slips past the visible suite" in text
    assert text.endswith("Some checks failed.")


async def test_a_referee_that_passes_on_the_buggy_version_fails(
    toy_material: Material, tmp_path: Path
) -> None:
    scoring = FakeScoring(toy_material.lock.commit, hidden_on_buggy="pass")

    report = await run(toy_material, scoring, tmp_path, regression=False)

    [failure] = report.failures()
    assert failure.check == REFEREE_FAILS_ON_BUGGY
    assert "did not fail" in failure.detail


async def test_a_referee_that_finds_no_tests_does_not_count_as_failing(
    toy_material: Material, tmp_path: Path
) -> None:
    scoring = FakeScoring(toy_material.lock.commit, hidden_on_buggy="none")

    report = await run(toy_material, scoring, tmp_path, regression=False)

    [failure] = report.failures()
    assert failure.check == REFEREE_FAILS_ON_BUGGY
    assert "no test results" in failure.detail


async def test_a_referee_that_fails_on_the_pinned_version_fails(
    toy_material: Material, tmp_path: Path
) -> None:
    scoring = FakeScoring(toy_material.lock.commit, hidden_on_pinned="fail")

    report = await run(toy_material, scoring, tmp_path)

    assert {f.check for f in report.failures()} == {
        REFEREE_PASSES_ON_PINNED,
        REGRESSION_PASSES_ON_PINNED,
    }


async def test_a_patch_that_does_not_apply_fails_and_stops(
    toy_material: Material, tmp_path: Path
) -> None:
    stale = make_bug(
        tmp_path / "bugs" / "stale",
        "--- a/status.txt\n+++ b/status.txt\n@@ -1 +1 @@\n-status: fine\n+status: broken\n",
        bug_id="stale",
    )
    material = Material(
        root=toy_material.root,
        lock=toy_material.lock,
        bugs=(stale,),
        regression=toy_material.regression,
        triage=(),
    )
    scoring = FakeScoring(material.lock.commit)

    report = await run(material, scoring, tmp_path, regression=False)

    assert [(f.check, f.passed) for f in report.findings] == [(PATCH_APPLIES, False)]
    assert "doesn't apply" in report.findings[0].detail
    assert scoring.calls == []


async def test_only_the_named_bugs_are_checked(toy_material: Material, tmp_path: Path) -> None:
    scoring = FakeScoring(toy_material.lock.commit)

    report = await run(
        toy_material, scoring, tmp_path, bug_ids=["status-says-okay"], regression=False
    )

    assert {f.subject for f in report.findings} == {"status-says-okay"}
    assert report.passed
