"""The sandbox container on the pinned stand-in: isolation, read-only mounts, commands and
clean-up (ARCHITECTURE.md 5 and 6)."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import docker
import docker.errors
import pytest
import pytest_asyncio

from cuttlefish.sandbox import (
    PathNotAllowed,
    Sandbox,
    WorkingCopy,
    WritePolicy,
    start_sandbox,
)
from tests.sandbox.conftest import run_git, standin_working_copy

pytestmark = pytest.mark.docker


def container_exists(name: str) -> bool:
    client = docker.from_env()
    try:
        client.containers.get(name)
    except docker.errors.NotFound:
        return False
    finally:
        client.close()
    return True


@pytest_asyncio.fixture(scope="module")
async def implement_sandbox(
    standin_source: Path, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[Sandbox]:
    """One Implement sandbox shared by the tests that leave its working copy unchanged."""
    copy = await standin_working_copy(1, tmp_path_factory.mktemp("workspaces"))
    async with start_sandbox(copy, WritePolicy.IMPLEMENT) as sandbox:
        yield sandbox


async def test_there_is_no_network(implement_sandbox: Sandbox) -> None:
    # The kernel may create idle tunnel devices in every namespace; only loopback is up.
    up = await implement_sandbox.run_command(
        "for i in /sys/class/net/*; do [ -f $i/flags ] && [ $(( $(cat $i/flags) & 1 )) -eq 1 ]"
        " && basename $i; done;"
        " true",
        timeout_s=10,
    )
    assert up.output.split() == ["lo"]
    routes = await implement_sandbox.run_command(
        "tail -n +2 /proc/net/route; grep -v ' lo$' /proc/net/ipv6_route; true", timeout_s=10
    )
    assert routes.output.strip() == ""

    fetch = await implement_sandbox.run_command(
        "node -e \"fetch('https://example.com', {signal: AbortSignal.timeout(5000)})"
        '.then(() => process.exit(0), () => process.exit(3))"',
        timeout_s=30,
    )
    assert fetch.exit_code == 3
    dns = await implement_sandbox.run_command("getent hosts example.com", timeout_s=10)
    assert dns.exit_code != 0


async def test_commands_run_offline_with_the_installed_dependencies(
    implement_sandbox: Sandbox,
) -> None:
    result = await implement_sandbox.run_command("pnpm exec tsc --version", timeout_s=60)
    assert result.exit_code == 0, result.output
    assert "Version" in result.output


async def test_there_are_no_secrets(
    standin_copy: WorkingCopy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CUTTLEFISH_TEST_SECRET", "do-not-leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "do-not-leak")
    async with start_sandbox(standin_copy, WritePolicy.IMPLEMENT) as sandbox:
        env = await sandbox.run_command("env", timeout_s=10)
        socket = await sandbox.run_command(
            "test -e /var/run/docker.sock || test -e /run/docker.sock", timeout_s=10
        )
    assert "do-not-leak" not in env.output
    assert "CUTTLEFISH_" not in env.output
    assert socket.exit_code != 0


async def test_the_container_is_locked_down(implement_sandbox: Sandbox) -> None:
    client = docker.from_env()
    try:
        host: dict[str, Any] = client.containers.get(implement_sandbox.name).attrs["HostConfig"]
    finally:
        client.close()
    assert host["NetworkMode"] == "none"
    assert host["ReadonlyRootfs"] is True
    assert host["CapDrop"] == ["ALL"]
    assert host["SecurityOpt"] == ["no-new-privileges"]
    assert host["Privileged"] is False
    assert host["Memory"] > 0
    assert host["NanoCpus"] > 0
    assert host["PidsLimit"] > 0

    root = await implement_sandbox.run_command("touch /usr/x", timeout_s=10)
    assert root.exit_code != 0
    user = await implement_sandbox.run_command("id -u", timeout_s=10)
    assert user.output.strip() != "0"


@pytest.mark.parametrize(
    "command",
    [
        "echo x >> package.json",
        "rm -f package.json",
        "mv package.json moved.json",
        "echo x >> src/db/schema.ts",
        "echo x >> .cuttlefish.yml",
        "rm -f e2e/health.spec.ts",
        "touch e2e/new.spec.ts",
        "touch e2e/cuttlefish/new.spec.ts",
        "echo x >> vitest.config.mts",
        "touch .git/evil && echo x > .git/HEAD",
        "rm -rf .github",
    ],
)
async def test_commands_cannot_change_protected_paths(
    implement_sandbox: Sandbox, command: str
) -> None:
    result = await implement_sandbox.run_command(command, timeout_s=10)
    assert result.exit_code != 0, result.output
    assert run_git(implement_sandbox.root, "status", "--porcelain") == ""


async def test_the_tool_refuses_protected_writes_too(implement_sandbox: Sandbox) -> None:
    with pytest.raises(PathNotAllowed):
        await implement_sandbox.write_file("package.json", "{}")
    with pytest.raises(PathNotAllowed):
        await implement_sandbox.edit_file("e2e/health.spec.ts", "test", "test.skip")


async def test_specify_may_write_only_the_acceptance_tests_dir(
    standin_copy: WorkingCopy,
) -> None:
    async with start_sandbox(standin_copy, WritePolicy.SPECIFY) as sandbox:
        allowed = await sandbox.run_command(
            "echo \"test('x', () => {})\" > e2e/cuttlefish/report.spec.ts", timeout_s=10
        )
        e2e = await sandbox.run_command("touch e2e/new.spec.ts", timeout_s=10)
        source = await sandbox.run_command("echo x >> src/lib/clock.ts", timeout_s=10)
        with pytest.raises(PathNotAllowed):
            await sandbox.write_file("src/lib/clock.ts", "x")
    assert allowed.exit_code == 0, allowed.output
    assert e2e.exit_code != 0
    # Source files are only protected from the tool in Specify; verify's diff check
    # sees anything a command changes.
    assert source.exit_code == 0
    assert (standin_copy.path / "e2e/cuttlefish/report.spec.ts").exists()


async def test_changes_commit_and_reset(standin_copy: WorkingCopy) -> None:
    async with start_sandbox(standin_copy, WritePolicy.IMPLEMENT) as sandbox:
        await sandbox.write_file("src/lib/by-tool.ts", "export const a = 1;\n")
        made = await sandbox.run_command("echo 'export {};' > src/lib/by-command.ts", timeout_s=10)
        assert made.exit_code == 0, made.output
        commit = await sandbox.commit("Step 1")
        assert commit is not None
        assert run_git(standin_copy.path, "show", "--name-only", "--format=", commit).split() == [
            "src/lib/by-command.ts",
            "src/lib/by-tool.ts",
        ]
        await sandbox.reset_to(standin_copy.base_commit)
        listed = await sandbox.run_command("ls src/lib/by-tool.ts", timeout_s=10)
    assert listed.exit_code != 0


async def test_output_and_exit_code(implement_sandbox: Sandbox) -> None:
    result = await implement_sandbox.run_command("echo out; echo err >&2; exit 3", timeout_s=10)
    assert result.exit_code == 3
    assert "out" in result.output
    assert "err" in result.output
    assert not result.timed_out


async def test_long_output_is_cut_in_the_middle(implement_sandbox: Sandbox) -> None:
    result = await implement_sandbox.run_command(
        "echo START; head -c 2000000 /dev/zero | tr '\\0' a; echo; echo END", timeout_s=30
    )
    assert result.output.startswith("START")
    assert result.output.rstrip().endswith("END")
    assert "bytes of output left out" in result.output
    assert len(result.output) < 300_000


async def test_a_command_is_stopped_at_its_time_limit(implement_sandbox: Sandbox) -> None:
    result = await implement_sandbox.run_command("sleep 60", timeout_s=2)
    assert result.timed_out
    assert result.exit_code != 0
    assert result.duration_ms < 20_000


async def test_no_process_outlives_its_command(implement_sandbox: Sandbox) -> None:
    started = await implement_sandbox.run_command(
        "nohup sleep 345 >/dev/null 2>&1 & echo started", timeout_s=10
    )
    assert "started" in started.output
    processes = await implement_sandbox.run_command(
        "cat /proc/[0-9]*/cmdline | tr '\\0' ' '", timeout_s=10
    )
    assert "sleep 345" not in processes.output


async def test_the_container_is_removed_afterwards(standin_copy: WorkingCopy) -> None:
    async with start_sandbox(standin_copy, WritePolicy.READ_ONLY) as sandbox:
        name = sandbox.name
        assert container_exists(name)
    assert not container_exists(name)

    names: list[str] = []

    async def fail_inside() -> None:
        async with start_sandbox(standin_copy, WritePolicy.READ_ONLY) as sandbox:
            names.append(sandbox.name)
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await fail_inside()
    assert not container_exists(names[0])
