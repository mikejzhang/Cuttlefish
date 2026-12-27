"""Fixtures for the evaluation's tests: a toy target app in git, a bug planted in it,
and a scripted scoring backend, so `check` is tested without Docker."""

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import pytest

from cuttlefish.evaluation.material import (
    Bug,
    BugSpec,
    FixSize,
    HiddenTest,
    Material,
    TargetAppLock,
)
from cuttlefish.evaluation.scoring_sandbox import (
    CheckOutcome,
    HiddenTestOutcome,
    VisibleChecks,
)

DATA = Path(__file__).parent / "data"
CORRECT = "status: ok\n"
BUGGY = "status: okay\n"
REPORT = {
    "title": "Status says okay",
    "steps_to_reproduce": "1. Open the status page",
    "expected_result": "It says ok",
    "actual_result": "It says okay",
    "page_url": "/status",
}


def git(repo: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(  # noqa: S603  (fixed git commands in tests)
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *args],  # noqa: S607
        cwd=repo,
        check=check,
        capture_output=True,
        text=True,
    ).stdout.strip()


@dataclass(frozen=True)
class ToyApp:
    repo: Path
    commit: str


@pytest.fixture
def toy_app(tmp_path: Path) -> ToyApp:
    """A one-file git repository standing in for the target app."""
    repo = tmp_path / "toy-app"
    repo.mkdir()
    git(repo, "init", "--quiet")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@localhost")
    (repo / "status.txt").write_text(CORRECT)
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "Correct version")
    return ToyApp(repo, git(repo, "rev-parse", "HEAD"))


def make_bug(folder: Path, patch_text: str, bug_id: str = "status-says-okay") -> Bug:
    folder.mkdir(parents=True)
    patch = folder / "plant.patch"
    patch.write_text(patch_text)
    referee = folder / "referee.spec.ts"
    referee.write_text("// referee\n")
    return Bug(
        id=bug_id,
        folder=folder,
        spec=BugSpec(
            title="Status says okay",
            feature="Status",
            tiers=("smoke",),
            true_fix=FixSize(files=1, lines=1),
        ),
        report=REPORT,
        patch=patch,
        referee=(HiddenTest(referee, f"e2e/referee/{bug_id}.spec.ts"),),
    )


@pytest.fixture
def toy_bug(toy_app: ToyApp, tmp_path: Path) -> Bug:
    """A bug whose patch turns `ok` into `okay`, made with git diff."""
    (toy_app.repo / "status.txt").write_text(BUGGY)
    patch_text = git(toy_app.repo, "diff") + "\n"
    git(toy_app.repo, "checkout", "--quiet", "--", ".")
    return make_bug(tmp_path / "bugs" / "status-says-okay", patch_text)


@pytest.fixture
def toy_material(toy_app: ToyApp, toy_bug: Bug, tmp_path: Path) -> Material:
    regression = tmp_path / "regression.spec.ts"
    regression.write_text("// regression\n")
    return Material(
        root=tmp_path,
        lock=TargetAppLock(repository=str(toy_app.repo), commit=toy_app.commit),
        bugs=(toy_bug,),
        regression=(HiddenTest(regression, "e2e/regression/regression.spec.ts"),),
        triage=(),
    )


type Result = Literal["pass", "fail", "none"]


@dataclass
class FakeScoring:
    """A scoring backend that answers by version: the pinned commit or any other
    (the buggy one). It reads the planted file, so a wrong commit can't go unnoticed."""

    pinned: str
    visible_on_buggy: bool = True
    hidden_on_buggy: Result = "fail"
    hidden_on_pinned: Result = "pass"
    calls: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])

    async def visible_checks(self, repo: Path, commit: str) -> VisibleChecks:
        version = self._version(repo, commit)
        self.calls.append(("visible", version))
        passed = self.visible_on_buggy if version == "buggy" else True
        outcome = CheckOutcome(passed, "" if passed else "1 failed: the order is wrong")
        return VisibleChecks(suite=outcome, lint_and_types=CheckOutcome(True, ""))

    async def hidden_tests(
        self, repo: Path, commit: str, tests: Sequence[HiddenTest]
    ) -> list[HiddenTestOutcome]:
        version = self._version(repo, commit)
        self.calls.append(("hidden", version))
        result = self.hidden_on_buggy if version == "buggy" else self.hidden_on_pinned
        return [
            HiddenTestOutcome(
                test=test.dest,
                passed=result == "pass",
                failed=result == "fail",
                summary=f"file tests: 1 {'passed' if result == 'pass' else 'failed'}"
                if result != "none"
                else "file tests: no test results",
                output="",
            )
            for test in tests
        ]

    def _version(self, repo: Path, commit: str) -> str:
        content = git(repo, "show", f"{commit}:status.txt") + "\n"
        version = "pinned" if commit == self.pinned else "buggy"
        assert content == (CORRECT if version == "pinned" else BUGGY), (version, content)
        return version
