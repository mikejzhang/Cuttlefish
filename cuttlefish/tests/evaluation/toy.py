"""A toy target app for runner tests: a real git repository with a `.cuttlefish.yml`,
one source file and a planted bug, plus a scoring backend that judges a commit by that
file's content. Real enough for working copies, path rules and git; no Docker."""

import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from cuttlefish.evaluation.material import (
    Bug,
    BugSpec,
    FixSize,
    HiddenTest,
    Material,
    TargetAppLock,
    TriageRequest,
)
from cuttlefish.evaluation.scoring_sandbox import CheckOutcome, HiddenTestOutcome, VisibleChecks

CONFIG = Path(__file__).parents[1] / "sandbox" / "data" / "standin.cuttlefish.yml"
SOURCE = "src/status.ts"
CORRECT = 'export const status = "ok";\n'
BUGGY = 'export const status = "okay";\n'
ACCEPTANCE_TEST = "e2e/cuttlefish/status.spec.ts"
REPORT = {
    "title": "Status says okay",
    "steps_to_reproduce": "1. Open the status page",
    "expected_result": "It says ok",
    "actual_result": "It says okay",
    "page_url": "/status",
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603  (fixed git commands in tests)
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def make_toy_app(folder: Path) -> tuple[Path, str]:
    """The correct version, committed. Returns the repository and its commit."""
    folder.mkdir(parents=True)
    git(folder, "init", "--quiet")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "user.email", "test@localhost")
    shutil.copyfile(CONFIG, folder / ".cuttlefish.yml")
    (folder / "src").mkdir()
    (folder / SOURCE).write_text(CORRECT)
    (folder / "package.json").write_text("{}\n")
    git(folder, "add", ".")
    git(folder, "commit", "--quiet", "-m", "Correct version")
    return folder, git(folder, "rev-parse", "HEAD")


def make_toy_material(root: Path, triage: Sequence[TriageRequest] = ()) -> Material:
    repo, commit = make_toy_app(root / "toy-app")
    (repo / SOURCE).write_text(BUGGY)
    patch = git(repo, "diff") + "\n"
    git(repo, "checkout", "--quiet", "--", ".")

    folder = root / "eval" / "bugs" / "status-says-okay"
    folder.mkdir(parents=True)
    (folder / "plant.patch").write_text(patch)
    referee = folder / "status.spec.ts"
    referee.write_text("// referee\n")
    regression = root / "eval" / "regression.spec.ts"
    regression.write_text("// regression\n")
    bug = Bug(
        id="status-says-okay",
        folder=folder,
        spec=BugSpec(
            title="Status says okay",
            feature="Status",
            tiers=("smoke",),
            true_fix=FixSize(files=1, lines=2),
        ),
        report=REPORT,
        patch=folder / "plant.patch",
        referee=(HiddenTest(referee, "e2e/referee/status.spec.ts"),),
    )
    return Material(
        root=root / "eval",
        lock=TargetAppLock(repository=str(repo), commit=commit),
        bugs=(bug,),
        regression=(HiddenTest(regression, "e2e/regression/regression.spec.ts"),),
        triage=tuple(triage),
    )


@dataclass
class ContentScoring:
    """Hidden tests pass when the source file is correct at the commit; the app's own
    checks always pass. Records what it was asked, by commit."""

    hidden_calls: list[tuple[str, tuple[str, ...]]] = field(
        default_factory=list[tuple[str, tuple[str, ...]]]
    )
    visible_calls: list[str] = field(default_factory=list[str])

    async def visible_checks(self, repo: Path, commit: str) -> VisibleChecks:
        self.visible_calls.append(commit)
        return VisibleChecks(suite=CheckOutcome(True, ""), lint_and_types=CheckOutcome(True, ""))

    async def hidden_tests(
        self, repo: Path, commit: str, tests: Sequence[HiddenTest]
    ) -> list[HiddenTestOutcome]:
        self.hidden_calls.append((commit, tuple(test.dest for test in tests)))
        correct = git(repo, "show", f"{commit}:{SOURCE}") + "\n" == CORRECT
        return [
            HiddenTestOutcome(
                test=test.dest,
                passed=correct,
                failed=not correct,
                summary="file tests: 1 passed" if correct else "file tests: 1 failed",
                output="",
            )
            for test in tests
        ]
