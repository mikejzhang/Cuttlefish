"""The sandbox image (deploy/sandbox/Dockerfile).

The image holds what `install` produces: node_modules, the package manager and
Playwright's browsers. So it is built only from the files `install` reads (the
manifests, lockfiles and package manager settings, `INSTALL_FILES`), taken from a commit
with `git archive`. Its tag is a hash of those files, the Dockerfile and the build
arguments. They are all protected paths, so every ticket based on commits that share
them uses the same image, and a change to any of them builds a new one. A label records
the commit it was first built from.
"""

import asyncio
import fcntl
import hashlib
import io
import json
import logging
import tarfile
import tempfile
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import docker
import docker.errors

from cuttlefish.config import get_settings
from cuttlefish.sandbox.git import git, git_bytes
from cuttlefish.target_app import TargetAppConfig

log = logging.getLogger(__name__)

IMAGE_REPOSITORY = "cuttlefish-sandbox"
DOCKERFILE_NAME = ".cuttlefish-sandbox.Dockerfile"
RECIPE_LABEL = "cuttlefish.recipe"
COMMIT_LABEL = "cuttlefish.target-commit"

# What `install` may read. Anything else in the target app is mounted at run time.
INSTALL_FILES = (
    "package.json",
    "**/package.json",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "package-lock.json",
    "npm-shrinkwrap.json",
    "yarn.lock",
    ".npmrc",
    ".yarnrc",
    ".yarnrc.yml",
    ".nvmrc",
    ".node-version",
    "patches/**",
    ".yarn/**",
)


class ImageBuildError(Exception):
    """The sandbox image could not be built."""


def dockerfile_path() -> Path:
    configured = get_settings().sandbox_dockerfile
    if configured is not None:
        return configured
    # src/cuttlefish/sandbox/image.py -> the repository root
    return Path(__file__).resolve().parents[4] / "deploy" / "sandbox" / "Dockerfile"


def image_tag(recipe: str) -> str:
    return f"{IMAGE_REPOSITORY}:{recipe[:24]}"


def build_args(config: TargetAppConfig) -> dict[str, str]:
    return {
        "NODE_VERSION": config.runtime.node,
        "PACKAGE_MANAGER": config.runtime.package_manager,
        "INSTALL_COMMAND": config.commands.install,
    }


def recipe_hash(dockerfile: bytes, args: dict[str, str], files: str) -> str:
    """`files` is `git ls-tree` output for the install files: modes, blob IDs, paths."""
    digest = hashlib.sha256(dockerfile)
    digest.update(json.dumps(args, sort_keys=True).encode())
    digest.update(files.encode())
    return digest.hexdigest()


async def install_files(repo: Path, commit: str) -> list[str]:
    """The paths in `commit` that `install` may read."""
    listing = await git("ls-tree", "-r", "-z", "--name-only", commit, cwd=repo)
    paths = [path for path in listing.split("\0") if path]
    return sorted(path for path in paths if _is_install_file(path))


def _is_install_file(path: str) -> bool:
    pure = PurePosixPath(path)
    if "node_modules" in pure.parts:
        return False
    return any(pure.full_match(pattern) for pattern in INSTALL_FILES)


@dataclass(frozen=True)
class ImageRecipe:
    tag: str
    recipe: str  # the full hash
    files: tuple[str, ...]  # the install files in the build context
    args: dict[str, str]
    dockerfile: bytes


async def image_recipe(repo: Path, commit: str, config: TargetAppConfig) -> ImageRecipe:
    dockerfile = dockerfile_path().read_bytes()
    args = build_args(config)
    paths = await install_files(repo, commit)
    if "package.json" not in paths:
        raise ImageBuildError(f"commit {commit[:12]} has no package.json")
    tree = await git("ls-tree", "-r", "--full-tree", commit, "--", *paths, cwd=repo)
    recipe = recipe_hash(dockerfile, args, tree)
    return ImageRecipe(image_tag(recipe), recipe, tuple(paths), args, dockerfile)


async def ensure_image(
    client: docker.DockerClient, repo: Path, commit: str, config: TargetAppConfig
) -> str:
    """Return the tag of the sandbox image for `commit`, building it if needed.

    `repo` is any git repository that has the commit (a ticket's working copy). Callers
    on the same computer that need the same missing image wait for one build, rather
    than each building it (parallel test workers, for example)."""
    recipe = await image_recipe(repo, commit, config)
    if await asyncio.to_thread(_has_image, client, recipe.tag, recipe.recipe):
        return recipe.tag
    async with _build_lock(recipe.recipe):
        # Another caller may have built it while this one waited.
        if await asyncio.to_thread(_has_image, client, recipe.tag, recipe.recipe):
            return recipe.tag
        archive = await git_bytes("archive", "--format=tar", commit, "--", *recipe.files, cwd=repo)
        context = _with_dockerfile(archive, recipe.dockerfile)
        log.info("building sandbox image %s from %s", recipe.tag, commit[:12])
        await asyncio.to_thread(
            _build, client, context, recipe.tag, recipe.args, commit, recipe.recipe
        )
    return recipe.tag


def build_lock_path(recipe: str) -> Path:
    """The lock file that one image's builders share. In the system's temporary folder,
    so every process on the computer (each with its own settings) finds the same one."""
    return Path(tempfile.gettempdir()) / f"cuttlefish-sandbox-image-{recipe[:24]}.lock"


@asynccontextmanager
async def _build_lock(recipe: str) -> AsyncGenerator[None]:
    """Hold an exclusive lock on the recipe's lock file. The operating system releases
    it if the process dies, so a crashed build never blocks the next one."""
    lock = await asyncio.to_thread(build_lock_path(recipe).open, "a")
    try:
        await asyncio.to_thread(fcntl.flock, lock, fcntl.LOCK_EX)
        yield
    finally:
        lock.close()  # closing the file releases the lock


def _has_image(client: docker.DockerClient, tag: str, recipe: str) -> bool:
    try:
        image = client.images.get(tag)
    except docker.errors.ImageNotFound:
        return False
    labels: dict[str, str] = image.labels or {}
    return labels.get(RECIPE_LABEL) == recipe


def _with_dockerfile(archive: bytes, dockerfile: bytes) -> io.BytesIO:
    buffer = io.BytesIO(archive)
    with tarfile.open(fileobj=buffer, mode="a") as tar:  # appends after the last member
        info = tarfile.TarInfo(DOCKERFILE_NAME)
        info.size = len(dockerfile)
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(dockerfile))
    buffer.seek(0)
    return buffer


def _build(
    client: docker.DockerClient,
    context: io.BytesIO,
    tag: str,
    args: dict[str, str],
    commit: str,
    recipe: str,
) -> None:
    tail: list[str] = []
    for chunk in client.api.build(  # pyright: ignore[reportUnknownVariableType]
        fileobj=context,
        custom_context=True,
        dockerfile=DOCKERFILE_NAME,
        tag=tag,
        buildargs=args,
        labels={COMMIT_LABEL: commit, RECIPE_LABEL: recipe},
        rm=True,
        forcerm=True,
        pull=False,
        decode=True,
    ):
        if not isinstance(chunk, dict):
            continue
        message: dict[str, object] = chunk  # pyright: ignore[reportUnknownVariableType]
        if "error" in message:
            log_tail = "".join(tail[-40:])
            raise ImageBuildError(f"building {tag} failed: {message['error']}\n{log_tail}")
        stream = message.get("stream")
        if isinstance(stream, str):
            tail.append(stream)
            del tail[:-200]
