"""Which image a commit uses, and building it once (no Docker needed)."""

import asyncio
import threading
import time
from collections.abc import Iterator
from typing import Any, cast

import docker
import docker.errors

from cuttlefish.sandbox import create_working_copy
from cuttlefish.sandbox.image import RECIPE_LABEL, ensure_image, image_recipe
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


class _FakeImage:
    def __init__(self, labels: dict[str, str]) -> None:
        self.labels = labels


class _FakeDocker:
    """Just what `ensure_image()` uses: looking an image up, and a slow build."""

    def __init__(self) -> None:
        self.builds = 0
        self.built: dict[str, _FakeImage] = {}
        self._lock = threading.Lock()
        self.images = self
        self.api = self

    def get(self, tag: str) -> _FakeImage:
        with self._lock:
            if tag not in self.built:
                raise docker.errors.ImageNotFound(tag)
            return self.built[tag]

    def build(self, *, tag: str, labels: dict[str, str], **_: Any) -> Iterator[dict[str, str]]:
        with self._lock:
            self.builds += 1
        time.sleep(0.3)  # long enough for the other caller to arrive and wait
        yield {"stream": "Step 1/1\n"}
        with self._lock:
            self.built[tag] = _FakeImage(labels)


async def test_callers_needing_the_same_image_wait_for_one_build(
    source_repo: SourceRepo,
) -> None:
    copy = await create_working_copy(1, str(source_repo.path), source_repo.first_commit)
    config = await copy.config()
    fake = _FakeDocker()
    client = cast(docker.DockerClient, fake)

    tags = await asyncio.gather(
        *(ensure_image(client, copy.path, copy.base_commit, config) for _ in range(3))
    )

    assert fake.builds == 1
    assert len(set(tags)) == 1
    recipe = await image_recipe(copy.path, copy.base_commit, config)
    assert fake.built[recipe.tag].labels[RECIPE_LABEL] == recipe.recipe
