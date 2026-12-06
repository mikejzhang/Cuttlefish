"""Verification (spec 7.5, ARCHITECTURE.md 4.2 and 5): plain code, no model call.

A change is accepted only if all four checks pass and no protected path changed:

1. the acceptance test **fails** on the original code (the base commit),
2. the acceptance test **passes** with the change,
3. the app's full existing test suite passes,
4. lint and type checks pass,

plus the third protected-path defence: the diff against the base commit must not touch
a protected path. Only the frozen acceptance test may differ from the base, and only
with its frozen content.

The frozen test comes from Postgres, not the working copy: verify writes the stored
version in and checks its hash, so the version that runs is the frozen one, whatever
happened in the working copy (7.3).
"""

import asyncio
import hashlib
import io
import shutil
import tarfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from cuttlefish.config import get_settings
from cuttlefish.sandbox.container import Sandbox, open_sandbox, start_sandbox
from cuttlefish.sandbox.files import WritePolicy
from cuttlefish.sandbox.git import git, git_bytes
from cuttlefish.sandbox.reports import TestStatus
from cuttlefish.sandbox.testing import TestRun, TestTarget
from cuttlefish.sandbox.working_copy import WorkingCopy
from cuttlefish.target_app import PathRules, normalise_path

FAILS_ON_ORIGINAL = "fails_on_original"
PASSES_WITH_CHANGE = "passes_with_change"
FULL_SUITE = "full_suite"
LINT_AND_TYPECHECK = "lint_and_typecheck"
MAX_CHECK_OUTPUT = 20_000


@dataclass(frozen=True)
class FrozenTest:
    path: str  # relative to the repository root
    content: str
    sha256: str

    @classmethod
    def of(cls, path: str, content: str) -> Self:
        return cls(normalise_path(path), content, sha256_text(content))


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    output: str  # what the check saw, for the agent and the owner; the end if long


@dataclass(frozen=True)
class VerifyResult:
    checks: tuple[CheckResult, ...]  # the four checks, in order
    protected_paths_changed: tuple[str, ...]  # against the base commit

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks) and not self.protected_paths_changed

    def check(self, name: str) -> CheckResult:
        return next(check for check in self.checks if check.name == name)


class FrozenTestMismatch(Exception):  # noqa: N818  (reads better at the raise site)
    """The frozen test's content doesn't match its stored hash: corruption, not an agent
    failure."""


def sha256_text(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


async def verify(copy: WorkingCopy, test: FrozenTest) -> VerifyResult:
    """Run the four checks of spec 7.5 and the protected-path diff check."""
    config = await copy.config()
    _check_frozen_test(config.rules, test)
    await write_frozen_test(copy.path, test)
    # Ignored files (build output, and anything like `.env.local` a command planted)
    # are removed so that only committed and tracked changes affect the checks.
    await git("clean", "--quiet", "-ffdX", cwd=copy.path)

    checks = [await check_fails_on_original(copy, test)]
    async with start_sandbox(copy, WritePolicy.READ_ONLY) as sandbox:
        checks.append(await check_passes_with_change(sandbox, test))
        checks.append(await check_full_suite(sandbox))
        checks.append(await check_lint_and_typecheck(sandbox))
    changed = await protected_paths_changed(copy, config.rules, test)
    return VerifyResult(tuple(checks), tuple(changed))


async def run_acceptance_test(copy: WorkingCopy, test: FrozenTest, at_commit: str) -> TestRun:
    """Run the frozen test against the app as it was at `at_commit`, in a fresh folder
    with no git history, leaving the working copy untouched."""
    config = await copy.config()
    _check_frozen_test(config.rules, test)
    folder = copy.scratch_dir / f"at-{uuid.uuid4().hex[:12]}"
    try:
        archive = await git_bytes("archive", "--format=tar", at_commit, cwd=copy.path)
        await asyncio.to_thread(_extract, archive, folder)
        await write_frozen_test(folder, test)
        async with open_sandbox(
            root=folder,
            repo=copy.path,
            image_commit=copy.base_commit,
            config=config,
            policy=WritePolicy.READ_ONLY,
            working_copy=None,
        ) as sandbox:
            return await sandbox.run_tests(TestTarget.file(test.path))
    finally:
        await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)


async def check_fails_on_original(copy: WorkingCopy, test: FrozenTest) -> CheckResult:
    """Check 1. It counts only if a test really ran and failed: a run that found no
    tests, or timed out, says nothing about the bug."""
    run = await run_acceptance_test(copy, test, copy.base_commit)
    failed = run.count(TestStatus.FAILED)
    passed = not run.passed and not run.timed_out and failed > 0
    reason = (
        f"the acceptance test fails on the original code ({failed} failed)"
        if passed
        else "the acceptance test must fail on the original code, and it did not"
    )
    return CheckResult(FAILS_ON_ORIGINAL, passed, _describe(reason, run))


async def check_passes_with_change(sandbox: Sandbox, test: FrozenTest) -> CheckResult:
    """Check 2: at least one test passed and none failed."""
    run = await sandbox.run_tests(TestTarget.file(test.path))
    passed = (
        run.passed
        and run.count(TestStatus.PASSED) + run.count(TestStatus.FLAKY) > 0
        and run.count(TestStatus.FAILED) == 0
    )
    reason = (
        "the acceptance test passes with the change"
        if passed
        else "the acceptance test must pass with the change, and it did not"
    )
    return CheckResult(PASSES_WITH_CHANGE, passed, _describe(reason, run))


async def check_full_suite(sandbox: Sandbox) -> CheckResult:
    """Check 3: the configured `test` command exits 0."""
    command = sandbox.config.commands.test
    result = await sandbox.run_command(command, get_settings().sandbox_test_timeout_s)
    passed = result.exit_code == 0 and not result.timed_out
    verdict = "passes" if passed else "fails"
    output = f"the full test suite ({command}) {verdict}\n\n{result.output}"
    return CheckResult(FULL_SUITE, passed, _tail(output))


async def check_lint_and_typecheck(sandbox: Sandbox) -> CheckResult:
    """Check 4: both `lint` and `typecheck` exit 0."""
    timeout = get_settings().sandbox_test_timeout_s
    parts: list[str] = []
    passed = True
    for name, command in (
        ("lint", sandbox.config.commands.lint),
        ("typecheck", sandbox.config.commands.typecheck),
    ):
        result = await sandbox.run_command(command, timeout)
        ok = result.exit_code == 0 and not result.timed_out
        passed = passed and ok
        parts.append(f"{name} ({command}): {'passes' if ok else 'fails'}\n{result.output}")
    return CheckResult(LINT_AND_TYPECHECK, passed, _tail("\n\n".join(parts)))


async def protected_paths_changed(
    copy: WorkingCopy, rules: PathRules, test: FrozenTest
) -> list[str]:
    """Protected paths that differ from the base commit, committed or not, new files
    included. The frozen test's path is allowed only if it holds the frozen content."""
    diff = await git(
        "diff", "--name-only", "--no-renames", "-z", copy.base_commit, "--", cwd=copy.path
    )
    untracked = await git("ls-files", "-z", "--others", "--exclude-standard", cwd=copy.path)
    paths = {name for name in (diff + untracked).split("\0") if name}
    changed: list[str] = []
    for path in sorted(paths):
        if path == test.path and _holds(copy.path / path, test):
            continue
        if rules.is_protected(path, include_acceptance_tests=True):
            changed.append(path)
    return changed


async def write_frozen_test(root: Path, test: FrozenTest) -> None:
    """Write the frozen test in and check, by reading it back, that it is intact."""
    target = root / test.path
    if target.is_symlink():
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(test.content, encoding="utf-8")
    if not _holds(target, test):
        raise FrozenTestMismatch(f"{test.path} does not match its frozen hash after writing")


def _check_frozen_test(rules: PathRules, test: FrozenTest) -> None:
    if sha256_text(test.content) != test.sha256:
        raise FrozenTestMismatch(f"the stored content of {test.path} does not match its hash")
    if not rules.in_acceptance_tests_dir(test.path):
        raise ValueError(f"{test.path} is not in {rules.acceptance_tests_dir}/")


def _holds(path: Path, test: FrozenTest) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    return hashlib.sha256(path.read_bytes()).hexdigest() == test.sha256


def _extract(archive: bytes, folder: Path) -> None:
    folder.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(folder, filter="data")


def _describe(reason: str, run: TestRun) -> str:
    lines = [reason, run.summary()]
    lines += [
        f"- {result.status}: {result.file} > {result.name}"
        + (f"\n  {result.message.splitlines()[0]}" if result.message else "")
        for result in run.results
    ]
    lines += run.report_errors
    return _tail("\n".join(lines) + "\n\n" + run.output)


def _tail(text: str) -> str:
    """Keep the start (the verdict and results) and the end (where errors usually are)."""
    if len(text) <= MAX_CHECK_OUTPUT:
        return text
    head = MAX_CHECK_OUTPUT // 4
    return text[:head] + "\n[...]\n" + text[-(MAX_CHECK_OUTPUT - head) :]
