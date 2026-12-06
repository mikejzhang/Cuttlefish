"""Everything that touches the target app's code: working copies and, in later pull
requests, the Docker sandbox, file operations, test runs and verification
(ARCHITECTURE.md sections 5 and 6)."""

from cuttlefish.sandbox.git import GitError
from cuttlefish.sandbox.working_copy import (
    WorkingCopy,
    WorkingCopyError,
    create_working_copy,
    open_working_copy,
)

__all__ = [
    "GitError",
    "WorkingCopy",
    "WorkingCopyError",
    "create_working_copy",
    "open_working_copy",
]
