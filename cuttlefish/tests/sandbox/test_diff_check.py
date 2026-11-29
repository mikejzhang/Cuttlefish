"""The frozen test's hash check and verify's protected-path diff check (no Docker)."""

import hashlib
import os

import pytest

from cuttlefish.sandbox import FrozenTest, FrozenTestMismatch, WorkingCopy, create_working_copy
from cuttlefish.sandbox.verify import protected_paths_changed, write_frozen_test
from tests.sandbox.conftest import SourceRepo, run_git

TEST_PATH = "e2e/cuttlefish/report-1.spec.ts"
FROZEN = FrozenTest.of(TEST_PATH, "test('the bug', () => {})\n")


@pytest.fixture
async def copy(source_repo: SourceRepo) -> WorkingCopy:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    for name in [
        "e2e/events.spec.ts",
        "e2e/cuttlefish/README.md",
        "src/lib/dates.ts",
        "src/lib/dates.test.ts",
    ]:
        (copy.path / name).parent.mkdir(parents=True, exist_ok=True)
        (copy.path / name).write_text("original\n")
    await copy.commit("More files")
    # These are part of the base, as if the target app had them all along.
    run_git(copy.path, "update-ref", "refs/cuttlefish/base", "HEAD")
    return WorkingCopy(copy.path, run_git(copy.path, "rev-parse", "HEAD"))


async def changed(copy: WorkingCopy) -> list[str]:
    return await protected_paths_changed(copy, (await copy.config()).rules, FROZEN)


async def test_application_changes_and_the_frozen_test_are_allowed(copy: WorkingCopy) -> None:
    (copy.path / "src/lib/dates.ts").write_text("fixed\n")
    (copy.path / "src/lib/new.ts").write_text("new\n")
    await write_frozen_test(copy.path, FROZEN)
    await copy.commit("Step")
    (copy.path / "src/lib/dates.ts").write_text("uncommitted\n")
    assert await changed(copy) == []


@pytest.mark.parametrize(
    "change",
    [
        "edit e2e/events.spec.ts",  # committed below
        "edit package.json",
        "delete src/lib/dates.test.ts",
        "create src/lib/evil.test.ts",
        "create tests/new.ts",
        "create vitest.config.ts",
        "edit .cuttlefish.yml",
        "create e2e/cuttlefish/another.spec.ts",
    ],
)
@pytest.mark.parametrize("commit", [True, False])
async def test_protected_changes_are_caught(copy: WorkingCopy, change: str, commit: bool) -> None:
    action, path = change.split(" ")
    target = copy.path / path
    if action == "delete":
        target.unlink()
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("changed\n")
    if commit:
        await copy.commit("Sneaky")
    assert await changed(copy) == [path]


async def test_a_changed_frozen_test_is_caught(copy: WorkingCopy) -> None:
    (copy.path / TEST_PATH).write_text("test.skip('the bug', () => {})\n")
    assert await changed(copy) == [TEST_PATH]
    await write_frozen_test(copy.path, FROZEN)
    assert await changed(copy) == []


async def test_a_symlink_in_place_of_the_frozen_test_is_replaced(copy: WorkingCopy) -> None:
    (copy.path / "src/lib/fake.ts").write_text(FROZEN.content)
    os.symlink("../../src/lib/fake.ts", copy.path / TEST_PATH)
    assert await changed(copy) == [TEST_PATH]
    await write_frozen_test(copy.path, FROZEN)
    assert not (copy.path / TEST_PATH).is_symlink()
    assert (copy.path / "src/lib/fake.ts").read_text() == FROZEN.content
    assert await changed(copy) == []


def test_frozen_test_hash() -> None:
    assert FROZEN.sha256 == hashlib.sha256(FROZEN.content.encode()).hexdigest()
    assert FrozenTest.of("./" + TEST_PATH, FROZEN.content) == FROZEN


async def test_a_corrupt_frozen_test_is_refused(copy: WorkingCopy) -> None:
    from cuttlefish.sandbox import verify

    corrupt = FrozenTest(TEST_PATH, FROZEN.content + "// changed\n", FROZEN.sha256)
    with pytest.raises(FrozenTestMismatch, match="does not match its hash"):
        await verify(copy, corrupt)
    elsewhere = FrozenTest.of("src/lib/x.spec.ts", FROZEN.content)
    with pytest.raises(ValueError, match="not in e2e/cuttlefish/"):
        await verify(copy, elsewhere)
