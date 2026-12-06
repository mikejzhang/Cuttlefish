"""Per-test results from Vitest's and Playwright's JSON reporters.

Both are fixed by ADR-0008. File paths come out relative to the repository root.
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Any, cast

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
MAX_MESSAGE = 4000


class TestStatus(StrEnum):
    __test__ = False  # not a pytest test class

    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    FLAKY = "flaky"  # failed, then passed on a retry


@dataclass(frozen=True)
class TestCaseResult:
    __test__ = False

    file: str  # relative to the repository root
    name: str  # describe blocks and title, joined with " > "
    status: TestStatus
    message: str = ""  # the failure, without colour codes


class ReportError(Exception):
    """A report is missing or not in the expected format."""


def parse_vitest(report: Any, app_dir: str) -> list[TestCaseResult]:
    """Vitest's `json` reporter (Jest's format)."""
    results: list[TestCaseResult] = []
    try:
        for file_result in _list(_dict(report)["testResults"]):
            file_data = _dict(file_result)
            file = _relative(str(file_data["name"]), app_dir)
            assertions = _list(file_data.get("assertionResults", []))
            if not assertions and file_data.get("status") == "failed":
                # The file failed before any test ran, for example a syntax error.
                message = _clean(str(file_data.get("message", "")))
                results.append(TestCaseResult(file, "(file)", TestStatus.FAILED, message))
            for assertion in assertions:
                data = _dict(assertion)
                titles = [str(t) for t in _list(data.get("ancestorTitles", []))]
                name = " > ".join([*titles, str(data["title"])])
                status = _vitest_status(str(data["status"]))
                messages = [str(m) for m in _list(data.get("failureMessages", []))]
                results.append(TestCaseResult(file, name, status, _clean("\n".join(messages))))
    except (KeyError, TypeError) as error:
        raise ReportError(f"unexpected Vitest report: {error}") from error
    return results


def parse_playwright(report: Any, app_dir: str) -> tuple[list[TestCaseResult], list[str]]:
    """Playwright's `json` reporter. Returns the results and any errors outside tests
    (for example "No tests found", or the web server failing to start)."""
    try:
        data = _dict(report)
        root = str(_dict(data.get("config", {})).get("rootDir", app_dir))
        results: list[TestCaseResult] = []
        for suite in _list(data.get("suites", [])):
            _walk_suite(_dict(suite), [], _relative(root, app_dir), results, top=True)
        errors = [_clean(str(_dict(e).get("message", e))) for e in _list(data.get("errors", []))]
    except (KeyError, TypeError) as error:
        raise ReportError(f"unexpected Playwright report: {error}") from error
    return results, errors


def _walk_suite(
    suite: dict[str, Any],
    titles: list[str],
    root: str,
    results: list[TestCaseResult],
    *,
    top: bool = False,
) -> None:
    # A top-level suite is a file, titled with its file name: leave that title out.
    # Nested suites are `describe` blocks.
    inner = titles if top else [*titles, str(suite.get("title", ""))]
    for spec in _list(suite.get("specs", [])):
        spec_data = _dict(spec)
        file = _join(root, str(spec_data["file"]))
        name = " > ".join([*inner, str(spec_data["title"])])
        for test in _list(spec_data.get("tests", [])):
            test_data = _dict(test)
            status = _playwright_status(str(test_data.get("status", "")))
            message = _playwright_message(_list(test_data.get("results", [])))
            results.append(TestCaseResult(file, name, status, message))
    for child in _list(suite.get("suites", [])):
        _walk_suite(_dict(child), inner, root, results)


def _playwright_message(attempts: list[Any]) -> str:
    messages: list[str] = []
    for attempt in attempts:
        for error in _list(_dict(attempt).get("errors", [])):
            messages.append(str(_dict(error).get("message", "")))
    return _clean("\n".join(messages))


def _vitest_status(status: str) -> TestStatus:
    match status:
        case "passed":
            return TestStatus.PASSED
        case "failed":
            return TestStatus.FAILED
        case _:  # skipped, pending, todo, disabled
            return TestStatus.SKIPPED


def _playwright_status(status: str) -> TestStatus:
    match status:
        case "expected":
            return TestStatus.PASSED
        case "flaky":
            return TestStatus.FLAKY
        case "skipped":
            return TestStatus.SKIPPED
        case _:  # unexpected
            return TestStatus.FAILED


def _relative(path: str, app_dir: str) -> str:
    pure = PurePosixPath(path)
    if pure.is_relative_to(app_dir):
        relative = pure.relative_to(app_dir).as_posix()
        return "" if relative == "." else relative
    return path


def _join(root: str, file: str) -> str:
    return f"{root}/{file}" if root else file


def _clean(message: str) -> str:
    message = _ANSI.sub("", message).strip()
    if len(message) > MAX_MESSAGE:
        message = message[:MAX_MESSAGE] + "\n[...]"
    return message


def _dict(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"expected an object, got {type(value).__name__}")
    return cast(dict[str, Any], value)


def _list(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"expected a list, got {type(value).__name__}")
    return cast(list[Any], value)
