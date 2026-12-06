"""Which paths a sandbox mounts read-only (no Docker needed)."""

import os
from pathlib import Path

from cuttlefish.sandbox import WorkingCopy, WritePolicy, create_working_copy
from cuttlefish.sandbox.container import read_only_paths
from tests.sandbox.conftest import SourceRepo


async def make_copy(source_repo: SourceRepo, tmp_path: Path) -> WorkingCopy:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    root = copy.path
    for name, text in {
        ".gitignore": ".env*.local\n/.next/\n",
        "e2e/events.spec.ts": "",
        "e2e/cuttlefish/report-1.spec.ts": "",
        "src/lib/dates.ts": "",
        "src/lib/dates.test.ts": "",
        "src/db/schema.ts": "",
        "vitest.config.mts": "",
        "README.md": "",
        ".env.local": "",
        ".next/server.js": "",
    }.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    # A link would be followed on the host: never mounted.
    os.symlink(tmp_path, root / "src" / "lib" / "linked.test.ts")
    return copy


async def test_protected_paths_are_mounted_read_only(
    source_repo: SourceRepo, tmp_path: Path
) -> None:
    copy = await make_copy(source_repo, tmp_path)
    config = await copy.config()

    paths = await read_only_paths(copy.path, config, WritePolicy.IMPLEMENT)

    assert sorted(paths) == [
        ".cuttlefish.yml",
        ".git",  # whole folders where a pattern covers them ...
        "e2e",
        "package.json",  # ... single files otherwise
        "src/db/schema.ts",
        "src/lib/dates.test.ts",
        "vitest.config.mts",
    ]


async def test_specify_mounts_the_same_paths(source_repo: SourceRepo, tmp_path: Path) -> None:
    # e2e/ stays read-only; start_sandbox() mounts the acceptance tests folder
    # writable on top of it.
    copy = await make_copy(source_repo, tmp_path)
    config = await copy.config()
    implement = await read_only_paths(copy.path, config, WritePolicy.IMPLEMENT)
    assert await read_only_paths(copy.path, config, WritePolicy.SPECIFY) == implement


async def test_an_unlisted_acceptance_tests_dir_is_still_read_only(
    source_repo: SourceRepo, tmp_path: Path
) -> None:
    copy = await make_copy(source_repo, tmp_path)
    config = (await copy.config()).model_copy(
        update={"acceptance_tests_dir": "acceptance", "protected": ()}
    )
    (copy.path / "acceptance").mkdir()
    (copy.path / "acceptance" / "t.spec.ts").write_text("")

    implement = await read_only_paths(copy.path, config, WritePolicy.IMPLEMENT)
    specify = await read_only_paths(copy.path, config, WritePolicy.SPECIFY)

    assert "acceptance" in implement
    assert "acceptance" not in specify
    assert {".git", ".cuttlefish.yml"} <= set(specify)
