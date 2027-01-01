"""Change size and the large-change threshold (interface H, spec 7.7)."""

from pathlib import Path

import pytest

from cuttlefish.changes import ChangeSize, change_size, is_large
from cuttlefish.db.models import OwnerSettings
from tests.github.fakes import run_git, write_files


def _repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    run_git(repo, "init", "--quiet", "-b", "main")
    write_files(repo, {"src/a.ts": "one\ntwo\nthree\n", "src/b.ts": "b\n"})
    run_git(repo, "add", ".")
    run_git(repo, "commit", "--quiet", "-m", "Base")
    return repo, run_git(repo, "rev-parse", "HEAD")


def _commit(repo: Path) -> str:
    run_git(repo, "add", "--all")
    run_git(repo, "commit", "--quiet", "-m", "Change")
    return run_git(repo, "rev-parse", "HEAD")


async def test_size_counts_added_and_removed_lines_without_the_acceptance_tests(
    tmp_path: Path,
) -> None:
    repo, base = _repo(tmp_path)
    write_files(repo, {"src/a.ts": "one\n2\nthree\nfour\n"})  # 1 removed, 2 added
    (repo / "src" / "b.ts").unlink()  # 1 removed
    write_files(repo, {"e2e/cuttlefish/bug.spec.ts": "a\nb\nc\n"})
    head = _commit(repo)

    assert await change_size(repo, base, head, exclude="e2e/cuttlefish/") == ChangeSize(2, 4)
    assert await change_size(repo, base, head) == ChangeSize(3, 7)


async def test_a_binary_file_counts_as_one_line(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    (repo / "logo.png").write_bytes(b"\x89PNG\x00\x01\x02")
    head = _commit(repo)

    assert await change_size(repo, base, head) == ChangeSize(1, 1)


@pytest.mark.parametrize(
    ("size", "large"),
    [
        (ChangeSize(5, 150), False),  # at the threshold: not large
        (ChangeSize(6, 10), True),  # more than 5 files
        (ChangeSize(1, 151), True),  # more than 150 lines
        (ChangeSize(0, 0), False),
    ],
)
def test_a_change_is_large_above_either_threshold(size: ChangeSize, large: bool) -> None:
    settings = OwnerSettings(large_change_files=5, large_change_lines=150)

    assert is_large(size, settings) is large
