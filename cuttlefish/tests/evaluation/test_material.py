"""The material in eval/ is complete and valid, and bad material is refused clearly."""

import tomllib
from collections import Counter
from pathlib import Path

import pytest

from cuttlefish.evaluation.material import (
    REFEREE_DIR,
    REGRESSION_DIR,
    MaterialError,
    load_bug,
    load_lock,
    load_material,
    load_triage_request,
)
from cuttlefish.request_types import load_request_types
from tests.sandbox.conftest import STANDIN_PIN

BUG_TYPE = load_request_types()["bug"]


def test_the_real_material_loads() -> None:
    material = load_material()

    assert len(material.bugs) >= 5
    assert len(material.regression) >= 3
    for bug in material.bugs:
        assert bug.referee, bug.id
        assert all(test.dest.startswith(f"{REFEREE_DIR}/") for test in bug.referee)
        assert bug.report["title"], bug.id
    assert all(test.dest.startswith(f"{REGRESSION_DIR}/") for test in material.regression)


def test_bugs_cover_different_features_and_the_smoke_tier() -> None:
    bugs = load_material().bugs

    assert len({bug.spec.feature for bug in bugs}) == len(bugs)
    assert sum("smoke" in bug.spec.tiers for bug in bugs) >= 5


def test_the_triage_set_covers_every_outcome() -> None:
    triage = load_material().triage

    counts = Counter(request.expected for request in triage)
    assert set(counts) == {"actionable", "duplicate", "needs_more_info", "out_of_scope"}
    assert min(counts.values()) >= 2
    assert len(triage) >= 12


def test_the_eval_pin_matches_the_sandbox_tests_pin() -> None:
    """CI's Docker job checks out the sandbox tests' pin, and the eval's Docker tests run
    against it, so the two must be the same commit."""
    sandbox_pin = tomllib.loads(STANDIN_PIN.read_text())["commit"]

    assert load_material().lock.commit == sandbox_pin


def test_a_report_missing_a_field_names_the_file(tmp_path: Path) -> None:
    folder = tmp_path / "bad-report"
    (folder / "referee").mkdir(parents=True)
    (folder / "referee" / "bad.spec.ts").write_text("")
    (folder / "plant.patch").write_text("diff --git a/x b/x\n")
    (folder / "bug.yml").write_text(
        "title: T\nfeature: F\ntiers: [smoke]\ntrue_fix: {files: 1, lines: 1}\n"
    )
    (folder / "report.yml").write_text("title: Something\n")

    with pytest.raises(MaterialError, match=r"report\.yml: not a valid bug report") as caught:
        load_bug(folder, BUG_TYPE)
    assert "steps_to_reproduce" in str(caught.value)


def test_a_bug_without_referee_tests_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "no-referee"
    (folder / "referee").mkdir(parents=True)
    (folder / "plant.patch").write_text("diff --git a/x b/x\n")
    (folder / "bug.yml").write_text(
        "title: T\nfeature: F\ntiers: []\ntrue_fix: {files: 1, lines: 1}\n"
    )
    (folder / "report.yml").write_text(
        "title: T\nsteps_to_reproduce: S\nexpected_result: E\nactual_result: A\npage_url: /\n"
    )

    with pytest.raises(MaterialError, match="no hidden tests"):
        load_bug(folder, BUG_TYPE)


def test_a_lock_needs_a_full_commit_id(tmp_path: Path) -> None:
    lock = tmp_path / "target-app.lock"
    lock.write_text('repository = "x"\ncommit = "c64f86a"\n')

    with pytest.raises(MaterialError, match="40-character"):
        load_lock(lock)


@pytest.mark.parametrize(
    ("expected", "original", "valid"),
    [("duplicate", True, True), ("duplicate", False, False), ("actionable", True, False)],
)
def test_only_a_duplicate_has_an_original(
    tmp_path: Path, expected: str, original: bool, valid: bool
) -> None:
    report = "{title: T, steps_to_reproduce: S, expected_result: E, actual_result: A, page_url: /}"
    path = tmp_path / "request.yml"
    path.write_text(
        f"expected: {expected}\nreport: {report}\n" + (f"original: {report}\n" if original else "")
    )

    if valid:
        assert load_triage_request(path, BUG_TYPE).original is not None
    else:
        with pytest.raises(MaterialError, match="original"):
            load_triage_request(path, BUG_TYPE)
