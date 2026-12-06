"""The file operations' write policy and path checks (no Docker needed)."""

import os
from pathlib import Path

import pytest

from cuttlefish.sandbox import (
    EditNotApplied,
    NoSuchFile,
    PathNotAllowed,
    ToolError,
    WorkingCopy,
    WritePolicy,
    create_working_copy,
)
from cuttlefish.sandbox.files import FileOperations
from tests.sandbox.conftest import SourceRepo


@pytest.fixture
async def copy(source_repo: SourceRepo) -> WorkingCopy:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    (copy.path / "e2e" / "cuttlefish").mkdir(parents=True)
    (copy.path / "e2e" / "events.spec.ts").write_text("test('events')\n")
    (copy.path / "src" / "lib").mkdir()
    (copy.path / "src" / "lib" / "dates.ts").write_text(
        "export const a = 1;\nexport const b = 1;\n"
    )
    return copy


async def files(copy: WorkingCopy, policy: WritePolicy) -> FileOperations:
    return FileOperations(copy.path, (await copy.config()).rules, policy)


async def test_implement_writes_application_source_only(copy: WorkingCopy) -> None:
    ops = await files(copy, WritePolicy.IMPLEMENT)
    await ops.write_file("src/lib/new/thing.ts", "export {};\n")
    assert (copy.path / "src/lib/new/thing.ts").read_text() == "export {};\n"

    for path in [
        "package.json",
        "e2e/events.spec.ts",
        "e2e/cuttlefish/report.spec.ts",
        "src/db/schema.ts",
        "src/lib/dates.test.ts",
        ".cuttlefish.yml",
        ".git/config",
        "README.md",
    ]:
        with pytest.raises(PathNotAllowed):
            await ops.write_file(path, "x")
    assert (copy.path / "package.json").read_text() == "{}\n"


async def test_specify_writes_the_acceptance_tests_dir_only(copy: WorkingCopy) -> None:
    ops = await files(copy, WritePolicy.SPECIFY)
    await ops.write_file("e2e/cuttlefish/report-1.spec.ts", "test('bug')\n")
    for path in ["src/lib/dates.ts", "e2e/events.spec.ts", "package.json"]:
        with pytest.raises(PathNotAllowed, match="e2e/cuttlefish/"):
            await ops.write_file(path, "x")


async def test_read_only_writes_nothing(copy: WorkingCopy) -> None:
    ops = await files(copy, WritePolicy.READ_ONLY)
    for path in ["src/lib/dates.ts", "e2e/cuttlefish/x.spec.ts"]:
        with pytest.raises(PathNotAllowed, match="no files may be written"):
            await ops.write_file(path, "x")
    assert "export const a" in await ops.read_file("src/lib/dates.ts")


@pytest.mark.parametrize("path", ["/etc/passwd", "../outside.ts", "src/../../outside.ts", ""])
async def test_paths_outside_the_repository_are_refused(copy: WorkingCopy, path: str) -> None:
    ops = await files(copy, WritePolicy.IMPLEMENT)
    with pytest.raises(PathNotAllowed):
        await ops.read_file(path)
    with pytest.raises(PathNotAllowed):
        await ops.write_file(path, "x")


async def test_symbolic_links_cannot_escape(copy: WorkingCopy, tmp_path: Path) -> None:
    secret = tmp_path / "host-secret.txt"
    secret.write_text("secret\n")
    os.symlink(secret, copy.path / "src" / "lib" / "leak.ts")
    os.symlink("../../e2e", copy.path / "src" / "lib" / "tests")
    os.symlink("../../package.json", copy.path / "src" / "lib" / "pkg.ts")
    ops = await files(copy, WritePolicy.IMPLEMENT)

    with pytest.raises(PathNotAllowed, match="outside the repository"):
        await ops.read_file("src/lib/leak.ts")
    with pytest.raises(PathNotAllowed):
        await ops.write_file("src/lib/leak.ts", "x")
    # A link inside the copy, to a protected file or through a linked folder.
    with pytest.raises(PathNotAllowed):
        await ops.write_file("src/lib/pkg.ts", "x")
    with pytest.raises(PathNotAllowed):
        await ops.write_file("src/lib/tests/events.spec.ts", "x")
    assert secret.read_text() == "secret\n"
    assert (copy.path / "package.json").read_text() == "{}\n"
    assert "src/lib/leak.ts" not in [m.file for m in await ops.search("secret")]


async def test_edit_needs_exactly_one_match(copy: WorkingCopy) -> None:
    ops = await files(copy, WritePolicy.IMPLEMENT)
    with pytest.raises(EditNotApplied, match="not found"):
        await ops.edit_file("src/lib/dates.ts", "missing", "x")
    with pytest.raises(EditNotApplied, match="2 times"):
        await ops.edit_file("src/lib/dates.ts", "= 1;", "= 2;")
    with pytest.raises(EditNotApplied):
        await ops.edit_file("src/lib/dates.ts", "", "x")
    await ops.edit_file("src/lib/dates.ts", "a = 1", "a = 2")
    assert await ops.read_file("src/lib/dates.ts") == "export const a = 2;\nexport const b = 1;\n"


async def test_edit_checks_the_policy_first(copy: WorkingCopy) -> None:
    ops = await files(copy, WritePolicy.IMPLEMENT)
    with pytest.raises(PathNotAllowed):
        await ops.edit_file("package.json", "{}", "{1}")
    with pytest.raises(NoSuchFile):
        await ops.edit_file("src/lib/missing.ts", "a", "b")


async def test_list_and_search(copy: WorkingCopy) -> None:
    (copy.path / ".gitignore").write_text("/build-output/\n")
    (copy.path / "build-output").mkdir()
    (copy.path / "build-output" / "bundle.js").write_text("export const a = 1;\n")
    ops = await files(copy, WritePolicy.READ_ONLY)

    assert await ops.list_files("src") == ["src/app.ts", "src/lib/dates.ts"]
    everything = await ops.list_files()
    assert ".cuttlefish.yml" in everything
    assert "build-output/bundle.js" not in everything  # ignored output is left out

    matches = await ops.search(r"const \w = 1")
    assert [(m.file, m.line) for m in matches] == [("src/lib/dates.ts", 1), ("src/lib/dates.ts", 2)]
    assert matches[0].text == "export const a = 1;"
    with pytest.raises(ToolError, match="regular expression"):
        await ops.search("(")
    with pytest.raises(NoSuchFile):
        await ops.read_file("src/missing.ts")
