from pathlib import Path

import pytest

from cuttlefish.sandbox import (
    WorkingCopyError,
    create_working_copy,
    open_working_copy,
)
from tests.sandbox.conftest import SourceRepo, run_git


async def test_a_working_copy_starts_at_the_commit(
    source_repo: SourceRepo, workspaces: Path
) -> None:
    copy = await create_working_copy(7, str(source_repo.path), source_repo.first_commit)

    assert copy.path == workspaces / "ticket-7" / "repo"
    assert copy.base_commit == source_repo.first_commit
    assert await copy.head() == source_repo.first_commit
    assert (copy.path / "src" / "app.ts").read_text() == "export const answer = 41;\n"
    assert run_git(copy.path, "branch", "--show-current") == "cuttlefish/ticket-7"
    assert run_git(copy.path, "remote") == ""
    assert (await copy.config()).acceptance_tests_dir == "e2e/cuttlefish"


async def test_a_short_commit_id_is_resolved(source_repo: SourceRepo) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.second_commit[:8])
    assert copy.base_commit == source_repo.second_commit


async def test_commit_records_changes_and_new_files(source_repo: SourceRepo) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    assert await copy.commit("Nothing yet") is None

    (copy.path / "src" / "app.ts").write_text("export const answer = 0;\n")
    (copy.path / "src" / "new.ts").write_text("export {};\n")
    commit = await copy.commit("Step 1")

    assert commit is not None
    assert commit == await copy.head()
    assert run_git(copy.path, "status", "--porcelain") == ""
    assert (
        run_git(copy.path, "log", "-1", "--format=%an <%ae>") == "Cuttlefish <cuttlefish@localhost>"
    )
    assert await copy.commit("Again") is None


async def test_reset_returns_to_a_commit_exactly(source_repo: SourceRepo) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    (copy.path / "src" / "app.ts").write_text("step 1\n")
    step_1 = await copy.commit("Step 1")
    assert step_1 is not None
    (copy.path / "src" / "app.ts").write_text("step 2\n")
    await copy.commit("Step 2")
    (copy.path / "src" / "app.ts").write_text("uncommitted\n")
    (copy.path / "src" / "untracked.ts").write_text("x\n")

    await copy.reset_to(step_1)

    assert await copy.head() == step_1
    assert (copy.path / "src" / "app.ts").read_text() == "step 1\n"
    assert not (copy.path / "src" / "untracked.ts").exists()


async def test_reset_refuses_an_unknown_commit(source_repo: SourceRepo) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    with pytest.raises(WorkingCopyError, match="not found"):
        await copy.reset_to("0" * 40)
    with pytest.raises(WorkingCopyError, match="invalid"):
        await copy.reset_to("--hard")


async def test_open_finds_the_copy_and_its_base(source_repo: SourceRepo) -> None:
    created = await create_working_copy(3, str(source_repo.path), source_repo.first_commit)
    (created.path / "src" / "app.ts").write_text("changed\n")
    await created.commit("Step 1")

    opened = await open_working_copy(3)

    assert opened == created
    assert await opened.head() != opened.base_commit


async def test_the_base_survives_the_source_moving_on(source_repo: SourceRepo) -> None:
    created = await create_working_copy(3, str(source_repo.path), source_repo.first_commit)
    (source_repo.path / "src" / "app.ts").write_text("later\n")
    run_git(source_repo.path, "commit", "--quiet", "-am", "Later")
    assert (await open_working_copy(3)).base_commit == created.base_commit


async def test_a_ticket_has_only_one_copy(source_repo: SourceRepo) -> None:
    await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    with pytest.raises(WorkingCopyError, match="already has"):
        await create_working_copy(1, str(source_repo.path), source_repo.first_commit)


async def test_errors_for_a_bad_source_commit_or_ticket(
    source_repo: SourceRepo, tmp_path: Path
) -> None:
    with pytest.raises(WorkingCopyError, match="could not clone"):
        await create_working_copy(1, str(tmp_path / "missing"), "main")
    with pytest.raises(WorkingCopyError, match="not found"):
        await create_working_copy(2, str(source_repo.path), "f" * 40)
    with pytest.raises(WorkingCopyError, match="no working copy"):
        await open_working_copy(99)


async def test_git_hooks_never_run(source_repo: SourceRepo, tmp_path: Path) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    marker = tmp_path / "hook-ran"
    for name in ("pre-commit", "post-commit", "post-checkout"):
        hook = copy.path / ".git" / "hooks" / name
        hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
        hook.chmod(0o755)
    (copy.path / "src" / "app.ts").write_text("changed\n")
    await copy.commit("Step")
    await copy.reset_to(copy.base_commit)
    assert not marker.exists()
