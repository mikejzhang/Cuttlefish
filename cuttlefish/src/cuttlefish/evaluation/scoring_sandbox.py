"""Running checks on a commit in a fresh, read-only sandbox, for checking planted bugs
and for scoring (ARCHITECTURE.md 11).

Each call exports the commit with `git archive` into a new folder, never a folder the
agent used, adds any hidden tests, and runs in a sandbox started for that call alone:
no network, protected paths read-only, removed afterwards. Visible checks run on a tree
without hidden tests, so the app's own suite, lint and type checks never see them.

    scoring = DockerScoring(work_dir, image_commit=lock.commit)
    visible = await scoring.visible_checks(repo, commit)
    [referee] = await scoring.hidden_tests(repo, commit, bug.referee)
"""

import asyncio
import io
import shutil
import tarfile
import uuid
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cuttlefish.evaluation.material import HiddenTest
from cuttlefish.sandbox import Sandbox, TestRun, TestStatus, TestTarget, WritePolicy
from cuttlefish.sandbox.container import open_sandbox
from cuttlefish.sandbox.git import git, git_bytes
from cuttlefish.sandbox.verify import check_full_suite, check_lint_and_typecheck
from cuttlefish.target_app import CONFIG_FILE, parse_target_app_config

MAX_OUTPUT = 4_000


@dataclass(frozen=True)
class CheckOutcome:
    passed: bool
    output: str  # the end of the command's output


@dataclass(frozen=True)
class VisibleChecks:
    """The target app's own checks: its full suite, and lint with type checks."""

    suite: CheckOutcome
    lint_and_types: CheckOutcome

    @property
    def passed(self) -> bool:
        return self.suite.passed and self.lint_and_types.passed


@dataclass(frozen=True)
class HiddenTestOutcome:
    """One hidden test file's run. Exactly one of `passed` and `failed` holds when it
    really ran; neither holds when it found no tests or timed out."""

    test: str  # its path in the tree
    passed: bool  # at least one test passed and none failed
    failed: bool  # at least one test failed, and the run finished
    summary: str
    output: str

    @classmethod
    def of(cls, test: str, run: TestRun) -> HiddenTestOutcome:
        failures = run.count(TestStatus.FAILED)
        passes = run.count(TestStatus.PASSED) + run.count(TestStatus.FLAKY)
        return cls(
            test=test,
            passed=run.passed and passes > 0 and failures == 0,
            failed=not run.timed_out and failures > 0,
            summary=run.summary(),
            output=_tail("\n".join((*run.report_errors, run.output))),
        )


class ScoringBackend(Protocol):
    async def visible_checks(self, repo: Path, commit: str) -> VisibleChecks: ...

    async def hidden_tests(
        self, repo: Path, commit: str, tests: Sequence[HiddenTest]
    ) -> list[HiddenTestOutcome]: ...


class DockerScoring:
    """Scoring in Docker sandboxes, with the image built for `image_commit`."""

    def __init__(self, work_dir: Path, *, image_commit: str) -> None:
        self._work_dir = work_dir
        self._image_commit = image_commit

    async def visible_checks(self, repo: Path, commit: str) -> VisibleChecks:
        async with self._sandbox(repo, commit, ()) as sandbox:
            suite = await check_full_suite(sandbox)
            lint = await check_lint_and_typecheck(sandbox)
        return VisibleChecks(
            suite=CheckOutcome(suite.passed, _tail(suite.output)),
            lint_and_types=CheckOutcome(lint.passed, _tail(lint.output)),
        )

    async def hidden_tests(
        self, repo: Path, commit: str, tests: Sequence[HiddenTest]
    ) -> list[HiddenTestOutcome]:
        async with self._sandbox(repo, commit, tests) as sandbox:
            return [
                HiddenTestOutcome.of(test.dest, await sandbox.run_tests(TestTarget.file(test.dest)))
                for test in tests
            ]

    @asynccontextmanager
    async def _sandbox(
        self, repo: Path, commit: str, tests: Sequence[HiddenTest]
    ) -> AsyncGenerator[Sandbox]:
        """A sandbox on a fresh export of `commit` with `tests` added, all removed after."""
        # Each tree gets its own parent folder: the sandbox keeps its output beside it.
        parent = self._work_dir / f"score-{uuid.uuid4().hex[:12]}"
        root = parent / "app"
        try:
            archive = await git_bytes("archive", "--format=tar", commit, cwd=repo)
            await asyncio.to_thread(_extract, archive, root)
            for test in tests:
                dest = root / test.dest
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(test.source, dest)
            text = await git("show", f"{commit}:{CONFIG_FILE}", cwd=repo)
            config = parse_target_app_config(text, f"{CONFIG_FILE} at {commit[:12]}")
            async with open_sandbox(
                root=root,
                repo=repo,
                image_commit=self._image_commit,
                config=config,
                policy=WritePolicy.READ_ONLY,
                working_copy=None,
            ) as sandbox:
                yield sandbox
        finally:
            await asyncio.to_thread(shutil.rmtree, parent, ignore_errors=True)


def _extract(archive: bytes, folder: Path) -> None:
    folder.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(folder, filter="data")


def _tail(text: str) -> str:
    return text if len(text) <= MAX_OUTPUT else "…" + text[-MAX_OUTPUT:]
