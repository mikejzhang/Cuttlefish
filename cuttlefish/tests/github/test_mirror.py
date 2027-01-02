"""The mirror and `refresh_mirror()` (interface G), against the fake GitHub, and git
runs that carry the token without writing it anywhere (4.7)."""

import base64
from pathlib import Path

from cuttlefish.config import Settings
from cuttlefish.github.app import GitHubApp
from cuttlefish.github.git import git_with_token, token_env
from cuttlefish.github.mirror import refresh_mirror
from tests.github.fakes import FakeGitHub, push_commit, run_git


async def test_the_first_refresh_creates_the_mirror_at_the_default_branch(
    settings: Settings, github_app: GitHubApp, remote: tuple[Path, str]
) -> None:
    head = await refresh_mirror(settings)

    mirror = settings.resolved_mirror_dir()
    assert head == remote[1]
    assert run_git(mirror, "rev-parse", "--is-bare-repository") == "true"
    assert run_git(mirror, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert run_git(mirror, "rev-parse", "HEAD") == head  # what the worker reads


async def test_a_refresh_picks_up_new_upstream_commits(
    settings: Settings, github_app: GitHubApp, remote: tuple[Path, str], tmp_path: Path
) -> None:
    await refresh_mirror(settings)
    newer = push_commit(remote[0], tmp_path / "upstream", {"src/other.ts": "export {};\n"})

    assert await refresh_mirror(settings) == newer
    assert run_git(settings.resolved_mirror_dir(), "rev-parse", "HEAD") == newer


async def test_the_mirror_follows_a_default_branch_other_than_main(
    settings: Settings, github_app: GitHubApp, fake_github: FakeGitHub, tmp_path: Path
) -> None:
    remote = Path(str(settings.github_git_url))
    run_git(remote, "branch", "trunk", "main")
    fake_github.default_branch = "trunk"
    newer = push_commit(remote, tmp_path / "upstream", {"x.txt": "x\n"}, branch="trunk")

    assert await refresh_mirror(settings) == newer
    assert run_git(settings.resolved_mirror_dir(), "symbolic-ref", "HEAD") == "refs/heads/trunk"


async def test_a_shallow_upstream_is_mirrored(
    settings: Settings, github_app: GitHubApp, remote: tuple[Path, str], tmp_path: Path
) -> None:
    # GitHub is never shallow, but a test's stand-in for it may be: CI checks out the
    # stand-in with only its pinned commit. Without --update-shallow, git fetch drops the
    # branch with a warning and still succeeds.
    newer = push_commit(remote[0], tmp_path / "upstream", {"src/other.ts": "export {};\n"})
    shallow = tmp_path / "shallow.git"
    run_git(
        tmp_path, "clone", "--quiet", "--bare", "--depth", "1", f"file://{remote[0]}", str(shallow)
    )
    assert run_git(shallow, "rev-parse", "--is-shallow-repository") == "true"
    settings = settings.model_copy(update={"github_git_url": str(shallow)})

    assert await refresh_mirror(settings, app=github_app) == newer
    assert run_git(settings.resolved_mirror_dir(), "rev-parse", "HEAD") == newer


async def test_without_a_configured_app_refresh_does_nothing(tmp_path: Path) -> None:
    settings = Settings(mirror_dir=tmp_path / "mirror.git")

    assert await refresh_mirror(settings) is None
    assert not settings.resolved_mirror_dir().exists()


def test_the_token_goes_to_git_in_the_environment_not_the_arguments() -> None:
    env = token_env("ghs_secret")

    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_CONFIG_KEY_0"] == "http.extraHeader"
    basic = base64.b64encode(b"x-access-token:ghs_secret").decode()
    assert env["GIT_CONFIG_VALUE_0"] == f"Authorization: Basic {basic}"
    assert "GIT_CONFIG_COUNT" not in token_env(None)


async def test_git_sees_the_token_as_an_http_header(tmp_path: Path) -> None:
    token = "t0k"  # noqa: S105  (made up)
    header = await git_with_token("config", "--get", "http.extraHeader", cwd=tmp_path, token=token)

    basic = base64.b64encode(b"x-access-token:t0k").decode()
    assert header.strip() == f"Authorization: Basic {basic}"
    assert not any(tmp_path.iterdir())  # noqa: ASYNC240  (nothing written to disk)
