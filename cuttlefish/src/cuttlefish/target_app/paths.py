"""Path rules from `.cuttlefish.yml`: which paths the agent may change (spec 7.4).

Patterns are globs relative to the repository root, matched with
`PurePosixPath.full_match`: `*` stays within one path segment and `**` matches any
number of segments, so `*.config.*` matches only at the root and `**/*.test.ts`
matches everywhere. `protected` wins over `editable` when both match.

Some paths are protected whatever the file says: Cuttlefish's own configuration and
git's metadata.
"""

from dataclasses import dataclass
from pathlib import PurePosixPath

ALWAYS_PROTECTED = (".cuttlefish.yml", ".git", ".git/**")


class InvalidPath(ValueError):  # noqa: N818  (reads better at the raise site)
    """A path that isn't a plain relative path inside the repository."""


def normalise_path(path: str) -> str:
    """Return `path` as a clean repository-relative POSIX path, or raise `InvalidPath`.

    Refuses absolute paths, `..` and the empty path; drops `.` segments and doubled or
    trailing slashes.
    """
    if not path or "\0" in path or "\\" in path:
        raise InvalidPath(f"invalid path {path!r}")
    pure = PurePosixPath(path)
    if pure.is_absolute():
        raise InvalidPath(f"path {path!r} must be relative to the repository root")
    parts = [part for part in pure.parts if part != "."]
    if not parts:
        raise InvalidPath(f"path {path!r} names the repository root")
    if ".." in parts:
        raise InvalidPath(f"path {path!r} must not contain '..'")
    return "/".join(parts)


def matches(path: str, patterns: tuple[str, ...]) -> bool:
    pure = PurePosixPath(path)
    return any(pure.full_match(pattern) for pattern in patterns)


@dataclass(frozen=True)
class PathRules:
    editable: tuple[str, ...]
    protected: tuple[str, ...]
    acceptance_tests_dir: str  # normalised, without a trailing slash

    @property
    def acceptance_tests_patterns(self) -> tuple[str, ...]:
        return (self.acceptance_tests_dir, f"{self.acceptance_tests_dir}/**")

    def is_protected(self, path: str, *, include_acceptance_tests: bool = False) -> bool:
        """Whether `path` is protected. Pass `include_acceptance_tests` outside Specify:
        then the acceptance tests folder (and the frozen test in it) is protected too,
        even if the file forgets to list it."""
        path = normalise_path(path)
        patterns = ALWAYS_PROTECTED + self.protected
        if include_acceptance_tests:
            patterns += self.acceptance_tests_patterns
        return matches(path, patterns)

    def is_editable(self, path: str) -> bool:
        """Whether Implement may write `path`: editable and not protected."""
        path = normalise_path(path)
        return matches(path, self.editable) and not self.is_protected(
            path, include_acceptance_tests=True
        )

    def in_acceptance_tests_dir(self, path: str) -> bool:
        """Whether Specify may write `path`: inside the acceptance tests folder.

        The folder usually sits inside a protected one (`e2e/**`); it is the one
        exception there. The paths in `ALWAYS_PROTECTED` still win.
        """
        path = normalise_path(path)
        return matches(path, (f"{self.acceptance_tests_dir}/**",)) and not matches(
            path, ALWAYS_PROTECTED
        )
