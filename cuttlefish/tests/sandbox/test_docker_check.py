"""Checking for Docker without the Docker library when its socket is missing
(tests/sandbox/conftest.py).

When the library can't connect, its socket is left for the garbage collector, and the
warning that pytest turns into an error at exit failed whole runs in which every test
passed (for example `pytest -m "not docker"` with Docker stopped).
"""

from pathlib import Path

import docker
import pytest

from tests.sandbox.conftest import docker_unavailable


def test_a_missing_socket_is_reported_without_calling_the_docker_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "docker.sock"
    monkeypatch.setenv("DOCKER_HOST", f"unix://{missing}")

    def from_env() -> None:
        raise AssertionError("the Docker library was called")

    monkeypatch.setattr(docker, "from_env", from_env)
    reason = docker_unavailable()
    assert reason is not None
    assert str(missing) in reason
