"""How big a change is, and whether it is large enough to flag (spec 7.7).

Large changes are flagged, not failed: a change over the owner's threshold is marked on
the ticket and the pull request so the owner reviews it carefully. The acceptance test
doesn't count towards the size.

    size = await change_size(repo, base, head, exclude="e2e/cuttlefish/")
    if is_large(size, owner_settings): ...

The evaluation uses the same count for its change-size metric (spec 10).
"""

from dataclasses import dataclass
from pathlib import Path

from cuttlefish.db.models import OwnerSettings
from cuttlefish.sandbox.git import git

__all__ = ["ChangeSize", "change_size", "is_large"]


@dataclass(frozen=True)
class ChangeSize:
    files: int
    lines: int  # added plus removed


async def change_size(repo: Path, base: str, head: str, *, exclude: str = "") -> ChangeSize:
    """Files and lines (added plus removed) changed from `base` to `head` in the git
    repository at `repo`, leaving out anything under `exclude`."""
    pathspec = ["--", ".", f":(exclude){exclude}"] if exclude else []
    numstat = await git("diff", "--numstat", "--no-renames", base, head, *pathspec, cwd=repo)
    files = lines = 0
    for row in numstat.splitlines():
        added, removed, _ = row.split("\t", 2)
        files += 1
        # Binary files show "-"; count them as one changed line.
        lines += (int(added) if added != "-" else 1) + (int(removed) if removed != "-" else 0)
    return ChangeSize(files, lines)


def is_large(size: ChangeSize, settings: OwnerSettings) -> bool:
    """More files or more lines than the owner's threshold (default 5 and 150)."""
    return size.files > settings.large_change_files or size.lines > settings.large_change_lines
