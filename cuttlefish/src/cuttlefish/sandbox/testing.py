"""Running the target app's tests with per-test results (ARCHITECTURE.md 5, `run_tests`).

The configured commands run with reporter options added (target app contract,
section 2): Vitest and Playwright write a JSON report into the sandbox's output folder,
which the host reads back. The exit code still decides whether the run passed.
"""

import json
import shlex
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from cuttlefish.sandbox.reports import (
    ReportError,
    TestCaseResult,
    TestStatus,
    parse_playwright,
    parse_vitest,
)
from cuttlefish.target_app import Commands, normalise_path


class TestKind(StrEnum):
    __test__ = False  # not a pytest test class

    UNIT = "unit"
    E2E = "e2e"
    FILE = "file"  # one end-to-end test file


@dataclass(frozen=True)
class TestTarget:
    __test__ = False

    kind: TestKind
    path: str | None = None  # for FILE, relative to the repository root

    @classmethod
    def unit(cls) -> TestTarget:
        return cls(TestKind.UNIT)

    @classmethod
    def e2e(cls) -> TestTarget:
        return cls(TestKind.E2E)

    @classmethod
    def file(cls, path: str) -> TestTarget:
        return cls(TestKind.FILE, normalise_path(path))


@dataclass(frozen=True)
class TestRun:
    __test__ = False

    target: TestTarget
    exit_code: int
    timed_out: bool
    duration_ms: int
    output: str  # the command's output, the middle cut if long
    results: tuple[TestCaseResult, ...] = ()
    # Why results are missing or incomplete: no report, or errors outside any test.
    report_errors: tuple[str, ...] = field(default=())

    @property
    def passed(self) -> bool:
        """The command succeeded (exit code 0). Per-test results don't change this."""
        return self.exit_code == 0 and not self.timed_out

    def count(self, status: TestStatus) -> int:
        return sum(1 for result in self.results if result.status is status)

    def summary(self) -> str:
        counts = ", ".join(
            f"{self.count(status)} {status}" for status in TestStatus if self.count(status)
        )
        state = "timed out" if self.timed_out else f"exit code {self.exit_code}"
        return f"{self.target.kind} tests: {counts or 'no test results'} ({state})"


@dataclass(frozen=True)
class TestCommand:
    __test__ = False

    command: str
    env: dict[str, str]
    report: str  # file name in the output folder
    runner: str  # "vitest" or "playwright"


def build_test_command(commands: Commands, target: TestTarget, output_dir: str) -> TestCommand:
    """The shell command for `target`, with the JSON reporter switched on."""
    report = f"report-{uuid.uuid4().hex[:12]}.json"
    report_path = f"{output_dir}/{report}"
    match target.kind:
        case TestKind.UNIT:
            command = (
                f"{commands.test_unit} --reporter=default --reporter=json "
                f"--outputFile.json={shlex.quote(report_path)}"
            )
            return TestCommand(command, {}, report, "vitest")
        case TestKind.E2E:
            base = commands.test_e2e
        case TestKind.FILE:
            if target.path is None:
                raise ValueError("a file target needs a path")
            base = commands.test_file.replace("{path}", shlex.quote(target.path))
    return TestCommand(
        f"{base} --reporter=list,json",
        {"PLAYWRIGHT_JSON_OUTPUT_FILE": report_path},
        report,
        "playwright",
    )


def read_report(
    command: TestCommand, output_dir: Path, app_dir: str
) -> tuple[tuple[TestCaseResult, ...], tuple[str, ...]]:
    path = output_dir / command.report
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return (), ("no test report was written; see the output",)
    except (OSError, ValueError) as error:
        return (), (f"the test report could not be read: {error}",)
    finally:
        path.unlink(missing_ok=True)
    try:
        if command.runner == "vitest":
            return tuple(parse_vitest(report, app_dir)), ()
        results, errors = parse_playwright(report, app_dir)
        return tuple(results), tuple(errors)
    except ReportError as error:
        return (), (str(error),)
