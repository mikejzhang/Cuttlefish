"""What the harness needs from the sandbox, as protocols, so tests can use a fake.

`cuttlefish.sandbox.Sandbox` satisfies `StageSandbox` as it is, and
`DockerSandboxBackend` passes straight through to `cuttlefish.sandbox`. The fake in
`tests/harness/` keeps the real file operations and git working copy and scripts only
what needs Docker: commands, test runs and verification.
"""

from contextlib import AbstractAsyncContextManager
from typing import Protocol

from cuttlefish import sandbox
from cuttlefish.sandbox import (
    CommandResult,
    FrozenTest,
    SearchMatch,
    TestRun,
    TestTarget,
    VerifyResult,
    WorkingCopy,
    WritePolicy,
)
from cuttlefish.target_app import TargetAppConfig

__all__ = ["DockerSandboxBackend", "SandboxBackend", "StageSandbox"]


class StageSandbox(Protocol):
    """A running sandbox on a ticket's working copy, as the tools use it."""

    config: TargetAppConfig
    policy: WritePolicy

    async def list_files(self, path: str = ".") -> list[str]: ...
    async def read_file(self, path: str) -> str: ...
    async def search(self, pattern: str, path: str = ".") -> list[SearchMatch]: ...
    async def write_file(self, path: str, content: str) -> None: ...
    async def edit_file(self, path: str, old: str, new: str) -> None: ...
    async def run_command(
        self, command: str, timeout_s: int, env: dict[str, str] | None = None
    ) -> CommandResult: ...
    async def run_tests(self, target: TestTarget) -> TestRun: ...
    async def commit(self, message: str) -> str | None: ...
    async def reset_to(self, commit: str) -> None: ...


class SandboxBackend(Protocol):
    """Working copies, sandboxes and the deterministic checks (PLAN.md, *Interfaces*)."""

    def start_sandbox(
        self, copy: WorkingCopy, policy: WritePolicy
    ) -> AbstractAsyncContextManager[StageSandbox]: ...
    async def create_working_copy(
        self, ticket_id: int, source: str, commit: str
    ) -> WorkingCopy: ...
    async def open_working_copy(self, ticket_id: int) -> WorkingCopy: ...
    async def run_acceptance_test(
        self, copy: WorkingCopy, test: FrozenTest, at_commit: str
    ) -> TestRun: ...
    async def verify(self, copy: WorkingCopy, test: FrozenTest) -> VerifyResult: ...


class DockerSandboxBackend:
    """The real thing: Docker sandboxes from `cuttlefish.sandbox`."""

    def start_sandbox(
        self, copy: WorkingCopy, policy: WritePolicy
    ) -> AbstractAsyncContextManager[StageSandbox]:
        return sandbox.start_sandbox(copy, policy)

    async def create_working_copy(self, ticket_id: int, source: str, commit: str) -> WorkingCopy:
        return await sandbox.create_working_copy(ticket_id, source, commit)

    async def open_working_copy(self, ticket_id: int) -> WorkingCopy:
        return await sandbox.open_working_copy(ticket_id)

    async def run_acceptance_test(
        self, copy: WorkingCopy, test: FrozenTest, at_commit: str
    ) -> TestRun:
        return await sandbox.run_acceptance_test(copy, test, at_commit)

    async def verify(self, copy: WorkingCopy, test: FrozenTest) -> VerifyResult:
        return await sandbox.verify(copy, test)
