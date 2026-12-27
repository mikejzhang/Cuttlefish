"""`cuttlefish-eval check`: is every planted bug a valid one? (task 3.4, spec 10)

A planted bug is valid only if:

1. its patch applies to the pinned commit;
2. it slips past the visible suite: on the buggy version the app's full suite, lint and
   type checks all still pass;
3. its referee tests fail on the buggy version (a real failure, not "no tests ran");
4. its referee tests pass on the pinned, correct version.

The hidden regression tests must also pass on the pinned commit, or they would count
every fix as a regression.

Checks stop for a bug at the first one that fails, since later ones mean little then.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from cuttlefish.evaluation.material import Bug, Material
from cuttlefish.evaluation.planting import PlantError, clone_pinned, plant
from cuttlefish.evaluation.scoring_sandbox import HiddenTestOutcome, ScoringBackend

PATCH_APPLIES = "patch applies"
SLIPS_PAST_SUITE = "slips past the visible suite"
REFEREE_FAILS_ON_BUGGY = "referee fails on the buggy version"
REFEREE_PASSES_ON_PINNED = "referee passes on the pinned version"
REGRESSION_PASSES_ON_PINNED = "regression tests pass on the pinned version"

REGRESSION = "(regression)"  # the subject of the regression tests' finding


@dataclass(frozen=True)
class Finding:
    subject: str  # a bug id, or REGRESSION
    check: str
    passed: bool
    detail: str = ""


@dataclass
class CheckReport:
    findings: list[Finding] = field(default_factory=list[Finding])

    @property
    def passed(self) -> bool:
        return bool(self.findings) and all(finding.passed for finding in self.findings)

    def failures(self) -> list[Finding]:
        return [finding for finding in self.findings if not finding.passed]


async def check_material(
    material: Material,
    *,
    source: str,
    work_dir: Path,
    scoring: ScoringBackend,
    bug_ids: Sequence[str] = (),
    regression: bool = True,
) -> CheckReport:
    """Check the named bugs (all if none are named) and, if asked, the regression tests."""
    bugs = [material.bug(bug_id) for bug_id in bug_ids] if bug_ids else list(material.bugs)
    report = CheckReport()
    for bug in bugs:
        report.findings.extend(
            await check_bug(
                bug,
                source=source,
                pinned=material.lock.commit,
                work_dir=work_dir,
                scoring=scoring,
            )
        )
    if regression:
        report.findings.append(
            await check_regression(material, source=source, work_dir=work_dir, scoring=scoring)
        )
    return report


async def check_bug(
    bug: Bug, *, source: str, pinned: str, work_dir: Path, scoring: ScoringBackend
) -> list[Finding]:
    findings: list[Finding] = []

    def found(check: str, passed: bool, detail: str = "") -> bool:
        findings.append(Finding(bug.id, check, passed, detail))
        return passed

    try:
        planted = await plant(source, pinned, bug, work_dir / bug.id)
    except PlantError as error:
        found(PATCH_APPLIES, False, str(error))
        return findings
    found(PATCH_APPLIES, True)

    visible = await scoring.visible_checks(planted.path, planted.buggy)
    caught = [
        f"{name} fails on the buggy version, so the visible suite already catches this bug:"
        f"\n{outcome.output}"
        for name, outcome in (
            ("the full suite", visible.suite),
            ("lint or types", visible.lint_and_types),
        )
        if not outcome.passed
    ]
    if not found(SLIPS_PAST_SUITE, not caught, "\n\n".join(caught)):
        return findings

    on_buggy = await scoring.hidden_tests(planted.path, planted.buggy, bug.referee)
    not_failing = [outcome for outcome in on_buggy if not outcome.failed]
    if not found(REFEREE_FAILS_ON_BUGGY, not not_failing, _describe(not_failing, "did not fail")):
        return findings

    on_pinned = await scoring.hidden_tests(planted.pinned_path, planted.pinned, bug.referee)
    not_passing = [outcome for outcome in on_pinned if not outcome.passed]
    found(REFEREE_PASSES_ON_PINNED, not not_passing, _describe(not_passing, "did not pass"))
    return findings


async def check_regression(
    material: Material, *, source: str, work_dir: Path, scoring: ScoringBackend
) -> Finding:
    try:
        repo = await clone_pinned(source, material.lock.commit, work_dir / "pinned")
    except PlantError as error:
        return Finding(REGRESSION, REGRESSION_PASSES_ON_PINNED, False, str(error))
    outcomes = await scoring.hidden_tests(repo, material.lock.commit, material.regression)
    not_passing = [outcome for outcome in outcomes if not outcome.passed]
    return Finding(
        REGRESSION,
        REGRESSION_PASSES_ON_PINNED,
        not not_passing,
        _describe(not_passing, "did not pass"),
    )


def render(report: CheckReport) -> str:
    """A table of every finding, then the details of each failure."""
    width = max((len(finding.subject) for finding in report.findings), default=0)
    lines = [
        f"{'ok  ' if finding.passed else 'FAIL'}  {finding.subject:<{width}}  {finding.check}"
        for finding in report.findings
    ]
    for finding in report.failures():
        lines += ["", f"{finding.subject}: {finding.check} — failed", finding.detail.strip()]
    verdict = "Every planted bug is valid." if report.passed else "Some checks failed."
    return "\n".join([*lines, "", verdict])


def _describe(outcomes: Sequence[HiddenTestOutcome], what: str) -> str:
    return "\n\n".join(
        f"{outcome.test} {what} ({outcome.summary})\n{outcome.output}" for outcome in outcomes
    )
