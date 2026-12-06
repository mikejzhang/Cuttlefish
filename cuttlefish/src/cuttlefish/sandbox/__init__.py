"""Everything that touches the target app's code: working copies, the Docker sandbox and
its file operations, test runs and verification (ARCHITECTURE.md sections 5 and 6).

    copy = await create_working_copy(ticket_id, source, commit)
    async with start_sandbox(copy, WritePolicy.IMPLEMENT) as sandbox:
        await sandbox.edit_file("src/lib/dates.ts", old, new)
        result = await sandbox.run_command("pnpm lint", timeout_s=120)
        await sandbox.commit("Fix the date check")
    result = await verify(copy, frozen_test)  # the four checks of spec 7.5
"""

from cuttlefish.sandbox.container import (
    CommandResult,
    Sandbox,
    SandboxError,
    remove_sandboxes,
    start_sandbox,
)
from cuttlefish.sandbox.files import (
    EditNotApplied,
    NoSuchFile,
    PathNotAllowed,
    SearchMatch,
    ToolError,
    WritePolicy,
)
from cuttlefish.sandbox.git import GitError
from cuttlefish.sandbox.image import ImageBuildError
from cuttlefish.sandbox.reports import TestCaseResult, TestStatus
from cuttlefish.sandbox.testing import TestKind, TestRun, TestTarget
from cuttlefish.sandbox.verify import (
    FAILS_ON_ORIGINAL,
    FULL_SUITE,
    LINT_AND_TYPECHECK,
    PASSES_WITH_CHANGE,
    CheckResult,
    FrozenTest,
    FrozenTestMismatch,
    VerifyResult,
    run_acceptance_test,
    verify,
)
from cuttlefish.sandbox.working_copy import (
    WorkingCopy,
    WorkingCopyError,
    create_working_copy,
    open_working_copy,
)

__all__ = [
    "FAILS_ON_ORIGINAL",
    "FULL_SUITE",
    "LINT_AND_TYPECHECK",
    "PASSES_WITH_CHANGE",
    "CheckResult",
    "CommandResult",
    "EditNotApplied",
    "FrozenTest",
    "FrozenTestMismatch",
    "GitError",
    "ImageBuildError",
    "NoSuchFile",
    "PathNotAllowed",
    "Sandbox",
    "SandboxError",
    "SearchMatch",
    "TestCaseResult",
    "TestKind",
    "TestRun",
    "TestStatus",
    "TestTarget",
    "ToolError",
    "VerifyResult",
    "WorkingCopy",
    "WorkingCopyError",
    "WritePolicy",
    "create_working_copy",
    "open_working_copy",
    "remove_sandboxes",
    "run_acceptance_test",
    "start_sandbox",
    "verify",
]
