"""A sandbox without Docker, for harness and worker tests.

The fake keeps everything that runs on the host for real: the git working copy (commit
and reset) and the file operations with the stage's write policy, so the first
protected-path defence is the real one. Only what needs a container is scripted:
`run_command`, `run_tests`, running the acceptance test on the original code, and
`verify`.
"""

from collections import deque
from collections.abc import AsyncGenerator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from cuttlefish import sandbox
from cuttlefish.sandbox import (
    FAILS_ON_ORIGINAL,
    FULL_SUITE,
    LINT_AND_TYPECHECK,
    PASSES_WITH_CHANGE,
    CheckResult,
    CommandResult,
    FrozenTest,
    SearchMatch,
    TestCaseResult,
    TestRun,
    TestStatus,
    TestTarget,
    VerifyResult,
    WorkingCopy,
    WritePolicy,
)
from cuttlefish.sandbox.files import FileOperations
from cuttlefish.target_app import TargetAppConfig

type CommandEffect = Callable[[str, WorkingCopy], CommandResult]


def make_test_run(target: TestTarget, *, failed: int = 0, passed: int = 0) -> TestRun:
    """A finished test run with `failed` failing and `passed` passing tests."""
    path = target.path or "tests/app.test.ts"
    results = tuple(
        TestCaseResult(path, f"case {i}", TestStatus.FAILED, "expected 42, got 41")
        for i in range(failed)
    ) + tuple(TestCaseResult(path, f"case {i}", TestStatus.PASSED) for i in range(passed))
    return TestRun(
        target=target,
        exit_code=1 if failed else 0,
        timed_out=False,
        duration_ms=10,
        output=f"{failed} failed, {passed} passed",
        results=results,
    )


def verify_result(*, failing: Iterable[str] = (), protected: Iterable[str] = ()) -> VerifyResult:
    """A verify result where the named checks fail and the rest pass."""
    failed = set(failing)
    names = (FAILS_ON_ORIGINAL, PASSES_WITH_CHANGE, FULL_SUITE, LINT_AND_TYPECHECK)
    return VerifyResult(
        checks=tuple(
            CheckResult(name, name not in failed, f"{name}: {'fails' if name in failed else 'ok'}")
            for name in names
        ),
        protected_paths_changed=tuple(protected),
    )


@dataclass
class SandboxScript:
    """What the Docker parts return, in order. Unscripted calls get a passing result
    (and, for the acceptance test on the original code, a failing one)."""

    commands: CommandEffect | None = None
    test_runs: deque[TestRun] = field(default_factory=deque[TestRun])
    acceptance_runs: deque[TestRun] = field(default_factory=deque[TestRun])
    verify_results: deque[VerifyResult] = field(default_factory=deque[VerifyResult])
    sandbox_error: Exception | None = None  # raised by every `start_sandbox`, if set


@dataclass
class Calls:
    """What the harness asked of the fake, for tests to check."""

    policies: list[WritePolicy] = field(default_factory=list[WritePolicy])
    commands: list[str] = field(default_factory=list[str])
    acceptance: list[tuple[FrozenTest, str]] = field(default_factory=list[tuple[FrozenTest, str]])
    verified: list[FrozenTest] = field(default_factory=list[FrozenTest])
    resets: list[str] = field(default_factory=list[str])
    sandboxes_open_during_verify: list[int] = field(default_factory=list[int])


class FakeSandbox:
    def __init__(
        self,
        copy: WorkingCopy,
        config: TargetAppConfig,
        policy: WritePolicy,
        script: SandboxScript,
        calls: Calls,
    ) -> None:
        self.config = config
        self.policy = policy
        self._copy = copy
        self._files = FileOperations(copy.path, config.rules, policy)
        self._script = script
        self._calls = calls

    async def list_files(self, path: str = ".") -> list[str]:
        return await self._files.list_files(path)

    async def read_file(self, path: str) -> str:
        return await self._files.read_file(path)

    async def search(self, pattern: str, path: str = ".") -> list[SearchMatch]:
        return await self._files.search(pattern, path)

    async def write_file(self, path: str, content: str) -> None:
        await self._files.write_file(path, content)

    async def edit_file(self, path: str, old: str, new: str) -> None:
        await self._files.edit_file(path, old, new)

    async def run_command(
        self, command: str, timeout_s: int, env: dict[str, str] | None = None
    ) -> CommandResult:
        self._calls.commands.append(command)
        if self._script.commands is not None:
            return self._script.commands(command, self._copy)
        return CommandResult(0, f"ran {command}", False, 1)

    async def run_tests(self, target: TestTarget) -> TestRun:
        if self._script.test_runs:
            return self._script.test_runs.popleft()
        return make_test_run(target, passed=1)

    async def commit(self, message: str) -> str | None:
        return await self._copy.commit(message)

    async def reset_to(self, commit: str) -> None:
        self._calls.resets.append(commit)
        await self._copy.reset_to(commit)


class FakeBackend:
    """A `SandboxBackend` over real working copies and `FakeSandbox`."""

    def __init__(self, script: SandboxScript | None = None) -> None:
        self.script = script or SandboxScript()
        self.calls = Calls()
        self.open_sandboxes = 0

    @asynccontextmanager
    async def start_sandbox(
        self, copy: WorkingCopy, policy: WritePolicy
    ) -> AsyncGenerator[FakeSandbox]:
        self.calls.policies.append(policy)
        if self.script.sandbox_error is not None:
            raise self.script.sandbox_error
        self.open_sandboxes += 1
        try:
            yield FakeSandbox(copy, await copy.config(), policy, self.script, self.calls)
        finally:
            self.open_sandboxes -= 1

    async def create_working_copy(self, ticket_id: int, source: str, commit: str) -> WorkingCopy:
        return await sandbox.create_working_copy(ticket_id, source, commit)

    async def open_working_copy(self, ticket_id: int) -> WorkingCopy:
        return await sandbox.open_working_copy(ticket_id)

    async def run_acceptance_test(
        self, copy: WorkingCopy, test: FrozenTest, at_commit: str
    ) -> TestRun:
        self.calls.acceptance.append((test, at_commit))
        if self.script.acceptance_runs:
            return self.script.acceptance_runs.popleft()
        return make_test_run(TestTarget.file(test.path), failed=1)

    async def verify(self, copy: WorkingCopy, test: FrozenTest) -> VerifyResult:
        self.calls.verified.append(test)
        self.calls.sandboxes_open_during_verify.append(self.open_sandboxes)
        if self.script.verify_results:
            return self.script.verify_results.popleft()
        return verify_result()
