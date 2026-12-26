"""The agent's tools (ARCHITECTURE.md 5): definitions for the model, handlers over the
ticket's sandbox.

Every tool runs inside the sandbox, through `StageSandbox`. Which files may be written
is the sandbox's write policy, not anything here: `write_file` and `edit_file` refuse
paths outside it (the first of the three protected-path defences). A refused or failed
tool comes back to the model as an error result it can act on; it never ends the loop.

Two tools end a pass of the loop with a **claim** that code then checks: `finish`
(both stages) and `escalate_to_owner` (Implement only, spec 7.4a). The escalation's
evidence is checked here, before it is accepted: it must name an existing, protected
file the agent cannot change itself. A claim without that evidence is refused, and the
agent carries on.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, TypedDict

from anthropic.types import ToolParam
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from cuttlefish.harness.sandbox import StageSandbox
from cuttlefish.sandbox import TestRun, TestStatus, TestTarget, ToolError, WritePolicy
from cuttlefish.target_app import InvalidPath, normalise_path

__all__ = [
    "FILE_CHANGING_TOOLS",
    "Claim",
    "EscalationKind",
    "ToolLimits",
    "ToolResult",
    "format_test_run",
    "run_tool",
    "tool_definitions",
    "tool_input_json",
    "truncate",
]

# Tools after which the harness commits the working copy (ARCHITECTURE.md 4.3).
# `run_command` is among them: a command can change files too.
FILE_CHANGING_TOOLS = frozenset({"write_file", "edit_file", "run_command"})
ENDING_TOOLS = frozenset({"finish", "escalate_to_owner"})

# Path segments and name parts that mark a test file, for `blocking_test` evidence.
_TEST_DIRS = frozenset({"test", "tests", "__tests__", "e2e", "spec"})
_TEST_MARKERS = (".test.", ".spec.")


class EscalationKind(StrEnum):
    """What blocks a fix within the rules (spec 7.4a)."""

    BLOCKING_TEST = "blocking_test"  # an existing test asserts the buggy behaviour
    SCHEMA_CHANGE = "schema_change"  # the fix needs a database schema change
    CONFIG_CHANGE = "config_change"  # the fix needs a configuration change


class Claim(TypedDict):
    """How a pass of the loop ended, as the model claimed it. Code checks it next."""

    tool: str  # finish or escalate_to_owner
    input: dict[str, Any]


@dataclass(frozen=True)
class ToolLimits:
    output_chars: int
    command_timeout_s: int


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool = False
    claim: Claim | None = None  # set when the tool ends the loop


# --- Inputs ------------------------------------------------------------------------------

type _Text = Annotated[str, StringConstraints(min_length=1)]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Path(_Input):
    path: _Text


class _Read(_Input):
    path: _Text
    start_line: Annotated[int, Field(ge=1)] | None = None
    end_line: Annotated[int, Field(ge=1)] | None = None


class _Search(_Input):
    pattern: _Text
    path: _Text


class _Write(_Input):
    path: _Text
    content: str


class _Edit(_Input):
    path: _Text
    old: _Text
    new: str


class _Command(_Input):
    command: _Text


class _Tests(_Input):
    kind: Literal["unit", "e2e", "file"]
    path: str | None = None


class _SpecifyFinish(_Input):
    test_path: _Text
    summary: _Text


class _ImplementFinish(_Input):
    summary: _Text


class _Escalation(_Input):
    kind: EscalationKind
    path: _Text
    detail: Annotated[str, StringConstraints(strip_whitespace=True, min_length=20)]


# --- Definitions -------------------------------------------------------------------------


def _tool(name: str, description: str, properties: dict[str, Any]) -> ToolParam:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


_STRING = {"type": "string"}
_LINE = {"type": ["integer", "null"]}

_COMMON: tuple[ToolParam, ...] = (
    _tool(
        "list_files",
        "List the files under a folder of the repository ('.' for all of it).",
        {"path": _STRING},
    ),
    _tool(
        "read_file",
        "Read a file of the repository, or only lines start_line to end_line of it "
        "(counting from 1, both included; null for the start or the end of the file).",
        {"path": _STRING, "start_line": _LINE, "end_line": _LINE},
    ),
    _tool(
        "search",
        "Find lines matching a regular expression (Python syntax) in files under a folder.",
        {"pattern": _STRING, "path": _STRING},
    ),
    _tool(
        "write_file",
        "Create or replace a file. Only files the current stage may change can be written.",
        {"path": _STRING, "content": _STRING},
    ),
    _tool(
        "edit_file",
        "Replace one exact piece of text in a file. `old` must appear exactly once.",
        {"path": _STRING, "old": _STRING, "new": _STRING},
    ),
    _tool(
        "run_command",
        "Run a shell command in the repository, inside a sandbox with no network.",
        {"command": _STRING},
    ),
    _tool(
        "run_tests",
        "Run the unit tests, the end-to-end tests, or one end-to-end test file (kind "
        "'file' with its path), and get each test's result.",
        {
            "kind": {"type": "string", "enum": ["unit", "e2e", "file"]},
            "path": {"type": ["string", "null"]},
        },
    ),
)

_SPECIFY_FINISH = _tool(
    "finish",
    "Finish: name the acceptance test file you wrote, which should fail on the current "
    "code because of the reported bug. Cuttlefish then runs it to check.",
    {"test_path": _STRING, "summary": _STRING},
)

_IMPLEMENT_FINISH = _tool(
    "finish",
    "Finish: say what you changed and why. Cuttlefish then verifies the change.",
    {"summary": _STRING},
)

_ESCALATE = _tool(
    "escalate_to_owner",
    "Stop and hand the ticket to the developer, only when the fix cannot be made by "
    "changing application code. Name the evidence: the existing test that asserts the "
    "buggy behaviour (blocking_test), or the schema or configuration file that must "
    "change (schema_change, config_change), and explain why in `detail`.",
    {
        "kind": {"type": "string", "enum": [kind.value for kind in EscalationKind]},
        "path": _STRING,
        "detail": _STRING,
    },
)


def tool_definitions(policy: WritePolicy) -> list[ToolParam]:
    """The tools for a stage, in a fixed order so the prompt's prefix can be cached."""
    match policy:
        case WritePolicy.SPECIFY:
            return [*_COMMON, _SPECIFY_FINISH]
        case WritePolicy.IMPLEMENT:
            return [*_COMMON, _IMPLEMENT_FINISH, _ESCALATE]
        case WritePolicy.READ_ONLY:
            raise ValueError("no agent stage runs with the read-only policy")


# --- Running a tool ----------------------------------------------------------------------


async def run_tool(
    sandbox: StageSandbox, name: str, tool_input: Mapping[str, Any], limits: ToolLimits
) -> ToolResult:
    """Run one tool call and return what the model sees. Never raises for the model's
    mistakes: refused paths, missing files, bad input and unknown tools are errors the
    model can read and correct."""
    allowed = {tool["name"] for tool in tool_definitions(sandbox.policy)}
    if name not in allowed:
        return ToolResult(f"There is no tool called {name!r} in this stage.", is_error=True)
    try:
        result = await _dispatch(sandbox, name, dict(tool_input), limits)
    except ValidationError as error:
        return ToolResult(f"Invalid input for {name}: {_validation_message(error)}", True)
    except (ToolError, InvalidPath) as error:
        return ToolResult(str(error), is_error=True)
    return ToolResult(truncate(result.content, limits.output_chars), result.is_error, result.claim)


async def _dispatch(
    sandbox: StageSandbox, name: str, data: dict[str, Any], limits: ToolLimits
) -> ToolResult:
    match name:
        case "list_files":
            files = await sandbox.list_files(_Path.model_validate(data).path)
            return ToolResult("\n".join(files) if files else "(no files)")
        case "read_file":
            read = _Read.model_validate(data)
            return ToolResult(_lines(await sandbox.read_file(read.path), read))
        case "search":
            query = _Search.model_validate(data)
            matches = await sandbox.search(query.pattern, query.path)
            lines = [f"{match.file}:{match.line}: {match.text}" for match in matches]
            return ToolResult("\n".join(lines) if lines else "(no matches)")
        case "write_file":
            write = _Write.model_validate(data)
            await sandbox.write_file(write.path, write.content)
            return ToolResult(f"Wrote {normalise_path(write.path)}.")
        case "edit_file":
            edit = _Edit.model_validate(data)
            await sandbox.edit_file(edit.path, edit.old, edit.new)
            return ToolResult(f"Edited {normalise_path(edit.path)}.")
        case "run_command":
            command = _Command.model_validate(data).command
            result = await sandbox.run_command(command, limits.command_timeout_s)
            state = "timed out" if result.timed_out else f"exit code {result.exit_code}"
            return ToolResult(f"{state}\n\n{result.output}", is_error=result.exit_code != 0)
        case "run_tests":
            tests = _Tests.model_validate(data)
            run = await sandbox.run_tests(_test_target(tests))
            return ToolResult(format_test_run(run), is_error=not run.passed)
        case "finish":
            model = _SpecifyFinish if sandbox.policy is WritePolicy.SPECIFY else _ImplementFinish
            claim = model.model_validate(data)
            return ToolResult("Finished.", claim=Claim(tool=name, input=claim.model_dump()))
        case "escalate_to_owner":
            escalation = _Escalation.model_validate(data)
            refusal = await _check_escalation(sandbox, escalation)
            if refusal:
                return ToolResult(
                    f"Not accepted: {refusal}. Carry on fixing the bug within the rules, or "
                    "escalate again with valid evidence.",
                    is_error=True,
                )
            evidence = escalation.model_dump(mode="json")
            evidence["path"] = normalise_path(escalation.path)
            return ToolResult(
                "Accepted: the ticket goes to the developer.",
                claim=Claim(tool=name, input=evidence),
            )
        case _:  # pragma: no cover  (names are checked against the definitions first)
            raise AssertionError(name)


def _lines(content: str, read: _Read) -> str:
    if read.start_line is None and read.end_line is None:
        return content
    lines = content.splitlines(keepends=True)
    start = read.start_line or 1
    end = min(read.end_line or len(lines), len(lines))
    if start > end:
        raise ToolError(f"{read.path} has {len(lines)} lines; lines {start} to {end} are empty")
    return f"[lines {start} to {end} of {len(lines)}]\n" + "".join(lines[start - 1 : end])


def _test_target(tests: _Tests) -> TestTarget:
    match tests.kind:
        case "unit":
            return TestTarget.unit()
        case "e2e":
            return TestTarget.e2e()
        case "file":
            if not tests.path:
                raise ToolError("run_tests with kind 'file' needs the test file's path")
            return TestTarget.file(tests.path)


async def _check_escalation(sandbox: StageSandbox, escalation: _Escalation) -> str | None:
    """Why the evidence isn't enough, or None if it is (spec 7.4a)."""
    path = normalise_path(escalation.path)
    rules = sandbox.config.rules
    if path not in await sandbox.list_files(path):
        return f"{path} does not exist; name an existing file"
    if rules.in_acceptance_tests_dir(path):
        return f"{path} is an acceptance test, not an existing test of the app"
    if not rules.is_protected(path, include_acceptance_tests=True):
        return f"{path} is not protected, so you can change it yourself"
    if escalation.kind is EscalationKind.BLOCKING_TEST and not _looks_like_a_test(path):
        return f"{path} is not a test file"
    return None


def _looks_like_a_test(path: str) -> bool:
    pure = PurePosixPath(path)
    return any(marker in pure.name for marker in _TEST_MARKERS) or bool(
        _TEST_DIRS.intersection(pure.parts[:-1])
    )


# --- Output ------------------------------------------------------------------------------


def format_test_run(run: TestRun) -> str:
    """A test run as the model reads it: the summary, each failure, then the output."""
    lines = [run.summary()]
    for result in run.results:
        if result.status in (TestStatus.FAILED, TestStatus.FLAKY):
            lines.append(f"- {result.status}: {result.file} > {result.name}")
            if result.message:
                lines.append(_indent(result.message))
    lines.extend(f"- {error}" for error in run.report_errors)
    return "\n".join(lines) + "\n\n" + run.output


def truncate(text: str, limit: int) -> str:
    """Keep the start and the end of a long text, where results and errors usually are,
    and say how to see what was cut."""
    if len(text) <= limit:
        return text
    head = limit // 3
    tail = limit - head
    cut = len(text) - head - tail
    marker = (
        f"[... {cut} of {len(text)} characters cut. To see them, read a file in parts with "
        "read_file's start_line and end_line, narrow a search, or filter a command's "
        "output ...]"
    )
    return f"{text[:head]}\n{marker}\n{text[-tail:]}"


def _indent(text: str) -> str:
    return "\n".join(f"  {line}" for line in text.splitlines())


def _validation_message(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in detail['loc']) or 'input'}: {detail['msg']}"
        for detail in error.errors()
    )


def tool_input_json(tool_input: object) -> str:
    """A tool call's input as compact JSON, for timeline events."""
    return json.dumps(tool_input, separators=(",", ":"), default=str)
