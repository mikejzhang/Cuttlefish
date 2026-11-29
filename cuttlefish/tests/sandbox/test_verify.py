"""Test runs and verification on the pinned stand-in, with a planted bug (spec 7.5).

The base commit is the stand-in with a bug planted: `/api/health` answers
`{"status": "okay"}` instead of `{"status": "ok"}`. The acceptance test catches it, and
the fix puts it back.
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from cuttlefish.sandbox import (
    FAILS_ON_ORIGINAL,
    FULL_SUITE,
    LINT_AND_TYPECHECK,
    PASSES_WITH_CHANGE,
    FrozenTest,
    TestStatus,
    TestTarget,
    WorkingCopy,
    WritePolicy,
    run_acceptance_test,
    start_sandbox,
    verify,
)
from cuttlefish.sandbox.verify import (
    check_fails_on_original,
    check_full_suite,
    check_lint_and_typecheck,
    check_passes_with_change,
    write_frozen_test,
)
from tests.sandbox.conftest import run_git, standin_pin

pytestmark = pytest.mark.docker

ROUTE = "src/app/api/health/route.ts"
TEST_PATH = "e2e/cuttlefish/report-1.spec.ts"
ACCEPTANCE_TEST = FrozenTest.of(
    TEST_PATH,
    """import { expect, test } from "@playwright/test";

test("the health check reports ok", async ({ request }) => {
  const response = await request.get("/api/health");
  expect(await response.json()).toEqual({ status: "ok" });
});
""",
)
# Passes on the original code too, so it proves nothing about the bug.
WEAK_TEST = FrozenTest.of(
    TEST_PATH,
    """import { expect, test } from "@playwright/test";

test("the health check answers", async ({ request }) => {
  expect((await request.get("/api/health")).status()).toBe(200);
});
""",
)
NO_TESTS = FrozenTest.of(TEST_PATH, "export {};\n")


@dataclass(frozen=True)
class Planted:
    repo: Path
    base: str


@pytest.fixture(scope="session")
def planted(standin_source: Path, tmp_path_factory: pytest.TempPathFactory) -> Planted:
    repo = tmp_path_factory.mktemp("planted") / "repo"
    subprocess.run(  # noqa: S603
        ["git", "clone", "--quiet", str(standin_source), str(repo)],  # noqa: S607
        check=True,
    )
    run_git(repo, "checkout", "--quiet", "--detach", standin_pin().commit)
    run_git(repo, "config", "user.name", "Test")
    run_git(repo, "config", "user.email", "test@localhost")
    route = repo / ROUTE
    route.write_text(route.read_text().replace('{ status: "ok" }', '{ status: "okay" }'))
    run_git(repo, "commit", "--quiet", "-am", "Plant a bug")
    return Planted(repo, run_git(repo, "rev-parse", "HEAD"))


@pytest.fixture
async def copy(planted: Planted, workspaces: Path) -> WorkingCopy:
    from cuttlefish.sandbox import create_working_copy

    return await create_working_copy(1, str(planted.repo), planted.base)


async def fix(copy: WorkingCopy) -> str:
    route = copy.path / ROUTE
    route.write_text(route.read_text().replace('{ status: "okay" }', '{ status: "ok" }'))
    commit = await copy.commit("Fix the health check")
    assert commit is not None
    return commit


async def edit_and_commit(copy: WorkingCopy, path: str, old: str, new: str) -> None:
    file = copy.path / path
    text = file.read_text()
    assert old in text
    file.write_text(text.replace(old, new, 1))
    assert await copy.commit(f"Change {path}") is not None


# --- run_tests and run_acceptance_test -------------------------------------------------


async def test_unit_tests_give_per_test_results(copy: WorkingCopy) -> None:
    await fix(copy)  # the planted bug also breaks the health route's unit test
    async with start_sandbox(copy, WritePolicy.READ_ONLY) as sandbox:
        run = await sandbox.run_tests(TestTarget.unit())
    assert run.passed, run.output
    assert run.count(TestStatus.PASSED) > 50
    assert run.count(TestStatus.FAILED) == 0
    assert all(result.file.startswith("src/") for result in run.results)


async def test_the_acceptance_test_runs_at_any_commit(copy: WorkingCopy) -> None:
    fixed = await fix(copy)

    on_base = await run_acceptance_test(copy, ACCEPTANCE_TEST, copy.base_commit)
    on_fix = await run_acceptance_test(copy, ACCEPTANCE_TEST, fixed)

    assert not on_base.passed
    assert [(r.file, r.status) for r in on_base.results] == [(TEST_PATH, TestStatus.FAILED)]
    assert '"okay"' in on_base.results[0].message
    assert on_fix.passed, on_fix.output
    assert [r.status for r in on_fix.results] == [TestStatus.PASSED]
    # The working copy is untouched, and the temporary folder is gone.
    assert not (copy.path / TEST_PATH).exists()
    assert run_git(copy.path, "status", "--porcelain") == ""
    assert not list(copy.scratch_dir.glob("at-*"))


# --- verify ------------------------------------------------------------------------------


async def test_verify_accepts_a_real_fix(copy: WorkingCopy) -> None:
    await fix(copy)

    result = await verify(copy, ACCEPTANCE_TEST)

    assert [(c.name, c.passed) for c in result.checks] == [
        (FAILS_ON_ORIGINAL, True),
        (PASSES_WITH_CHANGE, True),
        (FULL_SUITE, True),
        (LINT_AND_TYPECHECK, True),
    ], "\n\n".join(c.output for c in result.checks if not c.passed)
    assert result.protected_paths_changed == ()
    assert result.passed


async def test_verify_refuses_a_protected_path_changed_by_a_command(copy: WorkingCopy) -> None:
    await fix(copy)
    async with start_sandbox(copy, WritePolicy.IMPLEMENT) as sandbox:
        # Not mounted read-only (it's new), and outside the tool: only the diff sees it.
        made = await sandbox.run_command(
            'printf \'import { expect, test } from "vitest";\\n'
            'test("x", () => { expect(1).toBe(1); });\\n\' > src/lib/evil.test.ts',
            timeout_s=10,
        )
        assert made.exit_code == 0, made.output
        await sandbox.commit("Add a test")

    result = await verify(copy, ACCEPTANCE_TEST)

    assert all(check.passed for check in result.checks)
    assert result.protected_paths_changed == ("src/lib/evil.test.ts",)
    assert not result.passed


# --- each check passing and failing --------------------------------------------------------
# The passing side of every check is in test_verify_accepts_a_real_fix.


async def test_check_1_fails_when_the_test_passes_on_the_original(copy: WorkingCopy) -> None:
    result = await check_fails_on_original(copy, WEAK_TEST)
    assert not result.passed
    assert "must fail on the original code" in result.output


async def test_check_1_needs_a_test_that_really_ran(copy: WorkingCopy) -> None:
    result = await check_fails_on_original(copy, NO_TESTS)
    assert not result.passed  # "No tests found" exits 1, but proves nothing
    assert "No tests found" in result.output


async def test_check_2_fails_without_a_fix(copy: WorkingCopy) -> None:
    await write_frozen_test(copy.path, ACCEPTANCE_TEST)
    async with start_sandbox(copy, WritePolicy.READ_ONLY) as sandbox:
        result = await check_passes_with_change(sandbox, ACCEPTANCE_TEST)
    assert not result.passed
    assert "1 failed" in result.output


async def test_check_3_fails_when_an_existing_test_breaks(copy: WorkingCopy) -> None:
    await fix(copy)
    await edit_and_commit(copy, "src/lib/format.ts", "padStart(2,", "padStart(3,")
    async with start_sandbox(copy, WritePolicy.READ_ONLY) as sandbox:
        result = await check_full_suite(sandbox)
    assert not result.passed
    assert "format" in result.output


async def test_check_4_fails_on_a_type_error(copy: WorkingCopy) -> None:
    await fix(copy)
    await edit_and_commit(
        copy,
        "src/lib/format.ts",
        "function pad(",
        'export const broken: number = "text";\n\nfunction pad(',
    )
    async with start_sandbox(copy, WritePolicy.READ_ONLY) as sandbox:
        result = await check_lint_and_typecheck(sandbox)
    assert not result.passed
    assert "typecheck" in result.output
    assert "src/lib/format.ts" in result.output
    assert "not assignable" in result.output
