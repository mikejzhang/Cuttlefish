"""Scoring a change, the same way for Cuttlefish and the control (spec 10).

A change is scored in fresh read-only sandboxes, never the one the agent used: the
bug's referee tests and the hidden regression tests on the change, then the app's own
suite, lint and type checks. It counts as fixed only if all of them pass. Its size,
without the acceptance test, is compared with the true fix's.

    score = await score_change(scoring, repo, base=planted.buggy, final=head, bug=bug,
                               regression=material.regression, acceptance_dir="e2e/cuttlefish/")
"""

import tempfile
from collections.abc import Sequence
from pathlib import Path

from cuttlefish.evaluation.material import Bug, HiddenTest
from cuttlefish.evaluation.report import Score
from cuttlefish.evaluation.scoring_sandbox import ScoringBackend
from cuttlefish.sandbox.git import git


async def score_change(
    scoring: ScoringBackend,
    repo: Path,
    *,
    base: str,
    final: str,
    bug: Bug,
    regression: Sequence[HiddenTest],
    acceptance_dir: str,
) -> Score:
    referee = await scoring.hidden_tests(repo, final, bug.referee)
    regressions = await scoring.hidden_tests(repo, final, regression)
    visible = await scoring.visible_checks(repo, final)
    files, lines = await change_size(repo, base, final, exclude=acceptance_dir)
    true_fix = bug.spec.true_fix
    return Score(
        referee_passed=all(outcome.passed for outcome in referee),
        regression_passed=all(outcome.passed for outcome in regressions),
        suite_passed=visible.suite.passed,
        lint_and_types_passed=visible.lint_and_types.passed,
        files_changed=files,
        lines_changed=lines,
        within_2x=0 < files <= 2 * true_fix.files and 0 < lines <= 2 * true_fix.lines,
    )


async def change_size(repo: Path, base: str, final: str, *, exclude: str = "") -> tuple[int, int]:
    """Files and lines (added plus removed) changed from `base` to `final`, leaving out
    anything under `exclude`."""
    pathspec = ["--", ".", f":(exclude){exclude}"] if exclude else []
    numstat = await git("diff", "--numstat", "--no-renames", base, final, *pathspec, cwd=repo)
    files = lines = 0
    for row in numstat.splitlines():
        added, removed, _ = row.split("\t", 2)
        files += 1
        # Binary files show "-"; count them as one changed line.
        lines += (int(added) if added != "-" else 1) + (int(removed) if removed != "-" else 0)
    return files, lines


async def specified(
    scoring: ScoringBackend, repo: Path, *, pinned: str, test_path: str, test_content: str
) -> bool:
    """Whether Cuttlefish's frozen acceptance test passes on the pinned, correct version.
    With `failed_on_original` (checked by verify), that is the specification rate's test:
    the test fails on the bug and passes once it is fixed, so it tests the right thing."""
    with tempfile.TemporaryDirectory(prefix="acceptance-") as folder:
        source = Path(folder) / Path(test_path).name
        source.write_text(test_content, encoding="utf-8")
        [outcome] = await scoring.hidden_tests(repo, pinned, [HiddenTest(source, test_path)])
    return outcome.passed
