"""The sandbox image: one per target app commit (deploy/sandbox/Dockerfile).

The build context is `git archive <commit>` with the Dockerfile added, so the image
depends only on that commit, never on what is in a working tree. Its tag names the
commit; a label records a hash of the recipe (the Dockerfile and build arguments), so a
changed recipe builds a new image instead of reusing a stale one.
"""

import asyncio
import hashlib
import io
import json
import logging
import tarfile
from pathlib import Path

import docker
import docker.errors

from cuttlefish.config import get_settings
from cuttlefish.sandbox.git import git_bytes
from cuttlefish.target_app import TargetAppConfig

log = logging.getLogger(__name__)

IMAGE_REPOSITORY = "cuttlefish-sandbox"
DOCKERFILE_NAME = ".cuttlefish-sandbox.Dockerfile"
RECIPE_LABEL = "cuttlefish.recipe"
COMMIT_LABEL = "cuttlefish.target-commit"


class ImageBuildError(Exception):
    """The sandbox image could not be built."""


def dockerfile_path() -> Path:
    configured = get_settings().sandbox_dockerfile
    if configured is not None:
        return configured
    # src/cuttlefish/sandbox/image.py -> the repository root
    return Path(__file__).resolve().parents[4] / "deploy" / "sandbox" / "Dockerfile"


def image_tag(commit: str) -> str:
    return f"{IMAGE_REPOSITORY}:{commit}"


def build_args(config: TargetAppConfig) -> dict[str, str]:
    return {
        "NODE_VERSION": config.runtime.node,
        "PACKAGE_MANAGER": config.runtime.package_manager,
        "INSTALL_COMMAND": config.commands.install,
    }


def recipe_hash(dockerfile: bytes, args: dict[str, str]) -> str:
    digest = hashlib.sha256(dockerfile)
    digest.update(json.dumps(args, sort_keys=True).encode())
    return digest.hexdigest()


async def ensure_image(
    client: docker.DockerClient, repo: Path, commit: str, config: TargetAppConfig
) -> str:
    """Return the tag of the sandbox image for `commit`, building it if needed.

    `repo` is any git repository that has the commit (a ticket's working copy)."""
    dockerfile = dockerfile_path().read_bytes()
    args = build_args(config)
    recipe = recipe_hash(dockerfile, args)
    tag = image_tag(commit)
    if await asyncio.to_thread(_has_image, client, tag, recipe):
        return tag
    archive = await git_bytes("archive", "--format=tar", commit, cwd=repo)
    context = _with_dockerfile(archive, dockerfile)
    log.info("building sandbox image %s", tag)
    await asyncio.to_thread(_build, client, context, tag, args, commit, recipe)
    return tag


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
