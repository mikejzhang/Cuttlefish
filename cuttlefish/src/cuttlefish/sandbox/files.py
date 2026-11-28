"""The agent's file operations, run on the host against a working copy.

This is the first of the three protected-path defences (ARCHITECTURE.md 5): writes are
checked against the stage's write policy before they happen. The read-only mounts and
verify's diff check are the other two.

Every path is a plain path relative to the repository root. Symbolic links are followed
only to check where they lead: a path is refused if it, or what it resolves to, falls
outside the working copy or the policy. Commands in the sandbox could create a link to
a host file (`ln -s /Users/...`), which inside the container points nowhere but on the
host would be real, so this matters.
"""

import os
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from cuttlefish.sandbox.git import GitError, git
from cuttlefish.target_app import InvalidPath, PathRules, normalise_path

MAX_SEARCH_MATCHES = 200
MAX_SEARCH_FILE_BYTES = 1024 * 1024
MAX_MATCH_TEXT = 500


class WritePolicy(StrEnum):
    SPECIFY = "specify"  # writes only under acceptance_tests_dir
    IMPLEMENT = "implement"  # writes only to `editable` paths that aren't `protected`
    READ_ONLY = "read_only"  # verify and re-verify

    def allows(self, rules: PathRules, path: str) -> bool:
        match self:
            case WritePolicy.SPECIFY:
                return rules.in_acceptance_tests_dir(path)
            case WritePolicy.IMPLEMENT:
                return rules.is_editable(path)
            case WritePolicy.READ_ONLY:
                return False

    def protects_acceptance_tests(self) -> bool:
        """Outside Specify, the acceptance tests folder (with the frozen test) is
        protected like any other protected path."""
        return self is not WritePolicy.SPECIFY


class ToolError(Exception):
    """A file operation was refused or failed; the message is meant for the model."""


class PathNotAllowed(ToolError):  # noqa: N818  (the interface's name)
    def __init__(self, path: str, reason: str) -> None:
        self.path = path
        super().__init__(f"{path}: {reason}")


class EditNotApplied(ToolError):  # noqa: N818  (the interface's name)
    def __init__(self, path: str, occurrences: int) -> None:
        self.path = path
        self.occurrences = occurrences
        found = "was not found" if occurrences == 0 else f"was found {occurrences} times"
        super().__init__(f"{path}: the text to replace {found}; it must appear exactly once")


class NoSuchFile(ToolError):  # noqa: N818  (reads better at the raise site)
    def __init__(self, path: str) -> None:
        self.path = path
        super().__init__(f"{path}: no such file")


@dataclass(frozen=True)
class SearchMatch:
    file: str
    line: int  # from 1
    text: str


class FileOperations:
    def __init__(self, root: Path, rules: PathRules, policy: WritePolicy) -> None:
        self._root = root.resolve()
        self._rules = rules
        self._policy = policy

    async def list_files(self, path: str = ".") -> list[str]:
        """Files under `path`: tracked ones and new ones, without ignored build output."""
        prefix = self._prefix(path)
        try:
            output = await git(
                "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", prefix,
                cwd=self._root,
            )  # fmt: skip
        except GitError as error:
            raise ToolError(f"{path}: cannot list files") from error
        names = {name for name in output.split("\0") if name}
        return sorted(name for name in names if (self._root / name).is_file())

    async def read_file(self, path: str) -> str:
        rel, full = self._resolve(path)
        if not full.is_file():
            raise NoSuchFile(rel)
        return full.read_text(encoding="utf-8", errors="replace")

    async def search(self, pattern: str, path: str = ".") -> list[SearchMatch]:
        """Lines matching a Python regular expression, at most `MAX_SEARCH_MATCHES`."""
        try:
            regex = re.compile(pattern)
        except re.error as error:
            raise ToolError(f"invalid regular expression {pattern!r}: {error}") from error
        matches: list[SearchMatch] = []
        for name in await self.list_files(path):
            full = self._root / name
            if full.is_symlink() or full.stat().st_size > MAX_SEARCH_FILE_BYTES:
                continue
            data = full.read_bytes()
            if b"\0" in data[:8192]:
                continue  # binary
            for number, line in enumerate(data.decode(errors="replace").splitlines(), 1):
                if regex.search(line):
                    matches.append(SearchMatch(name, number, line[:MAX_MATCH_TEXT]))
                    if len(matches) >= MAX_SEARCH_MATCHES:
                        return matches
        return matches

    async def write_file(self, path: str, content: str) -> None:
        _, full = self._check_writable(path)
        full.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        descriptor = os.open(full, flags, 0o644)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(content)

    async def edit_file(self, path: str, old: str, new: str) -> None:
        """Replace `old` with `new`. `old` must appear exactly once."""
        rel, full = self._check_writable(path)
        if not full.is_file():
            raise NoSuchFile(rel)
        text = full.read_text(encoding="utf-8")
        occurrences = text.count(old) if old else 0
        if occurrences != 1:
            raise EditNotApplied(rel, occurrences)
        await self.write_file(rel, text.replace(old, new, 1))

    def _prefix(self, path: str) -> str:
        if path in (".", "", "./"):
            return "."
        rel, _ = self._resolve(path)
        return rel

    def _resolve(self, path: str) -> tuple[str, Path]:
        """The normalised relative path, and the real path it leads to inside the copy."""
        try:
            rel = normalise_path(path)
        except InvalidPath as error:
            raise PathNotAllowed(path, str(error)) from error
        real = (self._root / rel).resolve()
        if not real.is_relative_to(self._root):
            raise PathNotAllowed(rel, "leads outside the repository")
        return rel, real

    def _check_writable(self, path: str) -> tuple[str, Path]:
        rel, real = self._resolve(path)
        if (self._root / rel).is_symlink():
            raise PathNotAllowed(rel, "is a symbolic link; write to the file itself")
        targets = {rel, real.relative_to(self._root).as_posix()}
        for target in targets:
            if not self._policy.allows(self._rules, target):
                raise PathNotAllowed(target, self._refusal())
        return rel, real

    def _refusal(self) -> str:
        match self._policy:
            case WritePolicy.SPECIFY:
                return (
                    "may not be written while writing the acceptance test; "
                    f"write only under {self._rules.acceptance_tests_dir}/"
                )
            case WritePolicy.IMPLEMENT:
                return (
                    "is protected or outside the application source; "
                    f"editable paths: {', '.join(self._rules.editable)}"
                )
            case WritePolicy.READ_ONLY:
                return "no files may be written in this stage"
