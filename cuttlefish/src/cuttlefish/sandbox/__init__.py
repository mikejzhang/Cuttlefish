"""Everything that touches the target app's code: working copies, the Docker sandbox and
its file operations (ARCHITECTURE.md sections 5 and 6).

    copy = await create_working_copy(ticket_id, source, commit)
    async with start_sandbox(copy, WritePolicy.IMPLEMENT) as sandbox:
        await sandbox.edit_file("src/lib/dates.ts", old, new)
        result = await sandbox.run_command("pnpm lint", timeout_s=120)
        await sandbox.commit("Fix the date check")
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
from cuttlefish.sandbox.working_copy import (
    WorkingCopy,
    WorkingCopyError,
    create_working_copy,
    open_working_copy,
)

__all__ = [
    "CommandResult",
    "EditNotApplied",
    "GitError",
    "ImageBuildError",
    "NoSuchFile",
    "PathNotAllowed",
    "Sandbox",
    "SandboxError",
    "SearchMatch",
    "ToolError",
    "WorkingCopy",
    "WorkingCopyError",
    "WritePolicy",
    "create_working_copy",
    "open_working_copy",
    "remove_sandboxes",
    "start_sandbox",
]
