"""The agent's tools (ARCHITECTURE.md 5) over a sandbox, and the escalation evidence check."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio

from cuttlefish.harness.tools import ToolLimits, ToolResult, run_tool, tool_definitions, truncate
from cuttlefish.sandbox import TestTarget, WorkingCopy, WritePolicy
from tests.harness.fakes import FakeBackend, FakeSandbox, make_test_run

LIMITS = ToolLimits(output_chars=10_000, command_timeout_s=60)


@pytest_asyncio.fixture
async def implement(backend: FakeBackend, working_copy: WorkingCopy) -> AsyncIterator[FakeSandbox]:
    async with backend.start_sandbox(working_copy, WritePolicy.IMPLEMENT) as sandbox:
        yield sandbox


@pytest_asyncio.fixture
async def specify(backend: FakeBackend, working_copy: WorkingCopy) -> AsyncIterator[FakeSandbox]:
    async with backend.start_sandbox(working_copy, WritePolicy.SPECIFY) as sandbox:
        yield sandbox


async def call(sandbox: FakeSandbox, name: str, **tool_input: Any) -> ToolResult:
    return await run_tool(sandbox, name, tool_input, LIMITS)


def test_each_stage_gets_its_own_tools() -> None:
    specify_tools = [tool["name"] for tool in tool_definitions(WritePolicy.SPECIFY)]
    implement_tools = [tool["name"] for tool in tool_definitions(WritePolicy.IMPLEMENT)]
    common = ["list_files", "read_file", "search", "write_file", "edit_file", "run_command"]
    assert specify_tools == [*common, "run_tests", "finish"]
    assert implement_tools == [*common, "run_tests", "finish", "escalate_to_owner"]
    for tool in tool_definitions(WritePolicy.IMPLEMENT):
        assert tool.get("strict") is True
        schema: dict[str, object] = dict(tool["input_schema"])
        assert schema["additionalProperties"] is False


def test_no_agent_stage_runs_read_only() -> None:
    with pytest.raises(ValueError, match="read-only"):
        tool_definitions(WritePolicy.READ_ONLY)


async def test_reading_and_searching(implement: FakeSandbox) -> None:
    listing = await call(implement, "list_files", path="src")
    assert listing.content == "src/app.ts\nsrc/db/schema.ts"
    assert (await call(implement, "read_file", path="src/app.ts")).content == (
        "export const answer = 41;\n"
    )
    found = await call(implement, "search", pattern=r"answer\s*=", path=".")
    assert found.content == "src/app.ts:1: export const answer = 41;"
    assert (await call(implement, "search", pattern="nothing", path=".")).content == (
        "(no matches)"
    )


async def test_implement_writes_application_code_only(
    implement: FakeSandbox, working_copy: WorkingCopy
) -> None:
    edited = await call(implement, "edit_file", path="src/app.ts", old="41", new="42")
    assert not edited.is_error
    assert (working_copy.path / "src" / "app.ts").read_text() == "export const answer = 42;\n"

    for path in ("tests/app.test.ts", "src/db/schema.ts", "package.json", "e2e/cuttlefish/a.ts"):
        refused = await call(implement, "write_file", path=path, content="x")
        assert refused.is_error, path
        assert "protected or outside the application source" in refused.content


async def test_specify_writes_only_acceptance_tests(
    specify: FakeSandbox, working_copy: WorkingCopy
) -> None:
    written = await call(specify, "write_file", path="e2e/cuttlefish/bug.spec.ts", content="t")
    assert written.content == "Wrote e2e/cuttlefish/bug.spec.ts."
    refused = await call(specify, "edit_file", path="src/app.ts", old="41", new="42")
    assert refused.is_error
    assert "write only under e2e/cuttlefish/" in refused.content
    assert (working_copy.path / "src" / "app.ts").read_text() == "export const answer = 41;\n"


async def test_mistakes_come_back_as_errors(implement: FakeSandbox) -> None:
    cases = [
        (await call(implement, "edit_file", path="src/app.ts", old="nope", new="x"), "not found"),
        (await call(implement, "read_file", path="src/missing.ts"), "no such file"),
        (await call(implement, "read_file", path="../outside"), "must not contain '..'"),
        (await call(implement, "read_file", wrong="x"), "Invalid input for read_file"),
        (await call(implement, "search", pattern="(", path="."), "invalid regular expression"),
        (await call(implement, "run_tests", kind="file", path=None), "needs the test file"),
        (await call(implement, "delete_everything"), "no tool called"),
    ]
    for result, message in cases:
        assert result.is_error
        assert message in result.content


async def test_specify_has_no_escalation(specify: FakeSandbox) -> None:
    result = await call(specify, "escalate_to_owner", kind="blocking_test", path="a", detail="b")
    assert result.is_error
    assert "no tool called 'escalate_to_owner'" in result.content


async def test_commands_and_tests_report_their_results(
    implement: FakeSandbox, backend: FakeBackend
) -> None:
    command = await call(implement, "run_command", command="pnpm lint")
    assert command.content == "exit code 0\n\nran pnpm lint"
    assert backend.calls.commands == ["pnpm lint"]

    backend.script.test_runs.append(make_test_run(TestTarget.unit(), failed=1, passed=2))
    tests = await call(implement, "run_tests", kind="unit", path=None)
    assert tests.is_error
    assert tests.content.startswith("unit tests: 2 passed, 1 failed (exit code 1)")
    assert "- failed: tests/app.test.ts > case 0\n  expected 42, got 41" in tests.content


async def test_long_output_keeps_its_start_and_end(implement: FakeSandbox) -> None:
    limits = ToolLimits(output_chars=300, command_timeout_s=60)
    content = "".join(f"line {i}\n" for i in range(200))
    await call(implement, "write_file", path="src/long.ts", content=content)
    result = await run_tool(implement, "read_file", {"path": "src/long.ts"}, limits)
    assert result.content.startswith("line 0\n")
    assert result.content.endswith("line 199\n")
    assert "characters cut" in result.content
    assert len(result.content) < 300 + 200  # the limit, and the marker saying what was cut


def test_truncate_keeps_the_start_and_end_and_says_how_to_see_the_rest() -> None:
    assert truncate("short", 10) == "short"
    cut = truncate("x" * 30, 12)
    head, marker, tail = cut.split("\n")
    assert (head, tail) == ("xxxx", "xxxxxxxx")
    assert marker.startswith("[... 18 of 30 characters cut.")
    assert "start_line and end_line" in marker


async def test_read_file_reads_a_range_of_lines(implement: FakeSandbox) -> None:
    content = "".join(f"line {i}\n" for i in range(1, 11))
    await call(implement, "write_file", path="src/long.ts", content=content)

    middle = await call(implement, "read_file", path="src/long.ts", start_line=3, end_line=4)
    assert middle.content == "[lines 3 to 4 of 10]\nline 3\nline 4\n"
    end = await call(implement, "read_file", path="src/long.ts", start_line=9, end_line=None)
    assert end.content == "[lines 9 to 10 of 10]\nline 9\nline 10\n"
    whole = await call(implement, "read_file", path="src/long.ts", start_line=None, end_line=None)
    assert whole.content == content

    past_the_end = await call(
        implement, "read_file", path="src/long.ts", start_line=11, end_line=None
    )
    assert past_the_end.is_error
    assert "has 10 lines" in past_the_end.content
    zero = await call(implement, "read_file", path="src/long.ts", start_line=0, end_line=None)
    assert zero.is_error


async def test_finish_ends_the_loop_with_a_claim(
    specify: FakeSandbox, implement: FakeSandbox
) -> None:
    done = await call(specify, "finish", test_path="e2e/cuttlefish/bug.spec.ts", summary="ok")
    assert done.claim == {
        "tool": "finish",
        "input": {"test_path": "e2e/cuttlefish/bug.spec.ts", "summary": "ok"},
    }
    missing = await call(specify, "finish", summary="no test named")
    assert missing.is_error
    assert missing.claim is None
    fixed = await call(implement, "finish", summary="Fixed the off-by-one")
    assert fixed.claim == {"tool": "finish", "input": {"summary": "Fixed the off-by-one"}}


DETAIL = "This test asserts that the answer is 41, which is the reported bug."


async def test_escalation_with_evidence_is_accepted(implement: FakeSandbox) -> None:
    result = await call(
        implement, "escalate_to_owner", kind="blocking_test", path="./tests/app.test.ts",
        detail=DETAIL,
    )  # fmt: skip
    assert not result.is_error
    assert result.claim == {
        "tool": "escalate_to_owner",
        "input": {"kind": "blocking_test", "path": "tests/app.test.ts", "detail": DETAIL},
    }
    schema = await call(
        implement, "escalate_to_owner", kind="schema_change", path="src/db/schema.ts",
        detail="The fix needs a due_date column on the tasks table.",
    )  # fmt: skip
    assert schema.claim is not None


@pytest.mark.parametrize(
    ("kind", "path", "detail", "reason"),
    [
        ("blocking_test", "tests/missing.test.ts", DETAIL, "does not exist"),
        ("blocking_test", "src/app.ts", DETAIL, "not protected, so you can change it"),
        ("blocking_test", "package.json", DETAIL, "is not a test file"),
        ("blocking_test", "tests/app.test.ts", "too short", "detail"),
        ("config_change", "src/app.ts", DETAIL, "not protected"),
    ],
)
async def test_escalation_without_evidence_is_refused(
    implement: FakeSandbox, kind: str, path: str, detail: str, reason: str
) -> None:
    result = await call(implement, "escalate_to_owner", kind=kind, path=path, detail=detail)
    assert result.is_error
    assert result.claim is None
    assert reason in result.content


async def test_an_acceptance_test_is_not_a_blocking_test(
    specify: FakeSandbox, implement: FakeSandbox
) -> None:
    await call(specify, "write_file", path="e2e/cuttlefish/bug.spec.ts", content="t")
    result = await call(
        implement, "escalate_to_owner", kind="blocking_test", path="e2e/cuttlefish/bug.spec.ts",
        detail=DETAIL,
    )  # fmt: skip
    assert result.is_error
    assert "is an acceptance test" in result.content
