"""A preview gets its own copy of the verified commit and never runs in the working copy
(PLAN.md interface I)."""

from pathlib import Path

import pytest

from cuttlefish.previews.folder import copy_commit, remove_folder
from cuttlefish.sandbox import create_working_copy
from tests.sandbox.conftest import SourceRepo


async def test_it_copies_the_commit_without_history(
    source_repo: SourceRepo, tmp_path: Path
) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    (copy.path / "src" / "app.ts").write_text("export const answer = 0;\n")  # uncommitted
    folder = tmp_path / "preview"

    await copy_commit(copy, source_repo.second_commit, folder)

    assert (folder / "src" / "app.ts").read_text() == "export const answer = 42;\n"
    assert (folder / ".cuttlefish.yml").is_file()
    assert not (folder / ".git").exists()
    # The working copy is untouched.
    assert (copy.path / "src" / "app.ts").read_text() == "export const answer = 0;\n"


async def test_it_refuses_a_folder_that_exists(source_repo: SourceRepo, tmp_path: Path) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    folder = tmp_path / "preview"
    folder.mkdir()
    with pytest.raises(FileExistsError):
        await copy_commit(copy, source_repo.first_commit, folder)


async def test_remove_folder(source_repo: SourceRepo, tmp_path: Path) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    folder = tmp_path / "preview"
    await copy_commit(copy, source_repo.first_commit, folder)
    await remove_folder(folder)
    await remove_folder(folder)  # already gone: no error
    assert not folder.exists()
