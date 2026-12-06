"""Which image a commit uses (no Docker needed)."""

from cuttlefish.sandbox import create_working_copy
from cuttlefish.sandbox.image import image_recipe
from tests.sandbox.conftest import SourceRepo, run_git


async def test_commits_with_the_same_install_files_share_an_image(
    source_repo: SourceRepo,
) -> None:
    # The two commits differ only in src/app.ts.
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    config = await copy.config()

    first = await image_recipe(copy.path, source_repo.first_commit, config)
    second = await image_recipe(copy.path, source_repo.second_commit, config)

    assert first.files == ("package.json",)
    assert first.tag == second.tag
    assert first.tag.startswith("cuttlefish-sandbox:")


async def test_a_dependency_or_config_change_builds_a_new_image(
    source_repo: SourceRepo,
) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    config = await copy.config()
    before = await image_recipe(copy.path, copy.base_commit, config)

    (copy.path / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    (copy.path / "src" / "node_modules").mkdir()
    (copy.path / "src" / "node_modules" / "package.json").write_text("{}\n")
    run_git(copy.path, "add", "--force", "--all")
    lockfile = await copy.commit("Add a lockfile")
    assert lockfile is not None
    after = await image_recipe(copy.path, lockfile, config)

    assert after.files == ("package.json", "pnpm-lock.yaml")  # node_modules never
    assert after.tag != before.tag
    newer_node = config.model_copy(
        update={"runtime": config.runtime.model_copy(update={"node": "24"})}
    )
    assert (await image_recipe(copy.path, lockfile, newer_node)).tag != after.tag
