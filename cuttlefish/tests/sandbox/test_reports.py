"""Parsing Vitest's and Playwright's JSON reports (saved from real runs in the sandbox)."""

import json
from pathlib import Path
from typing import Any

import pytest

from cuttlefish.sandbox import TestStatus, TestTarget
from cuttlefish.sandbox.reports import ReportError, parse_playwright, parse_vitest
from cuttlefish.sandbox.testing import TestKind, build_test_command
from tests.sandbox.conftest import DATA
from tests.sandbox.test_target_app_config import standin_config

REPORTS = DATA / "reports"


def load(name: str) -> Any:
    return json.loads((REPORTS / name).read_text())


def test_vitest_results() -> None:
    results = parse_vitest(load("vitest.json"), "/app")

    by_name = {result.name: result for result in results}
    passed = by_name["seed > produces identical data every time"]
    assert passed.file == "src/db/seed.test.ts"
    assert passed.status is TestStatus.PASSED
    failed = by_name["seed > a failing case"]
    assert failed.status is TestStatus.FAILED
    assert failed.message.startswith("AssertionError: expected 1 to be 2")  # colours removed
    assert by_name["seed > skipped case"].status is TestStatus.SKIPPED
    broken = by_name["(file)"]
    assert (broken.file, broken.status) == ("src/lib/broken.test.ts", TestStatus.FAILED)
    assert "SyntaxError" in broken.message


def test_playwright_results() -> None:
    results, errors = parse_playwright(load("playwright.json"), "/app")

    assert errors == []
    assert [(r.file, r.name, r.status) for r in results] == [
        ("e2e/cuttlefish/sample.spec.ts", "passes", TestStatus.PASSED),
        ("e2e/cuttlefish/sample.spec.ts", "fails on purpose", TestStatus.FAILED),
        ("e2e/cuttlefish/sample.spec.ts", "reporting > nested passes", TestStatus.PASSED),
    ]
    assert "toBeVisible" in results[1].message
    assert "\x1b[" not in results[1].message


def test_playwright_errors_outside_tests() -> None:
    results, errors = parse_playwright(load("playwright-no-tests.json"), "/app")
    assert results == []
    assert errors[0].startswith("Error: No tests found")


BAD_REPORTS: list[object] = [[], {"testResults": "x"}, {"testResults": [{}]}]


@pytest.mark.parametrize("report", BAD_REPORTS)
def test_unexpected_reports_are_refused(report: object) -> None:
    with pytest.raises(ReportError):
        parse_vitest(report, "/app")
    with pytest.raises(ReportError):
        parse_playwright([report], "/app")


def test_commands_get_the_json_reporter() -> None:
    commands = standin_config().commands

    unit = build_test_command(commands, TestTarget.unit(), "/out")
    assert unit.command.startswith("pnpm test:unit --reporter=default --reporter=json")
    assert f"--outputFile.json=/out/{unit.report}" in unit.command
    assert unit.env == {}

    e2e = build_test_command(commands, TestTarget.e2e(), "/out")
    assert e2e.command == "pnpm test:e2e --reporter=list,json"
    assert e2e.env == {"PLAYWRIGHT_JSON_OUTPUT_FILE": f"/out/{e2e.report}"}

    file = build_test_command(commands, TestTarget.file("e2e/cuttlefish/a b.spec.ts"), "/out")
    assert (
        file.command
        == "pnpm exec playwright test 'e2e/cuttlefish/a b.spec.ts' --reporter=list,json"
    )


def test_a_file_target_must_be_a_plain_relative_path() -> None:
    assert TestTarget.file("./e2e//x.spec.ts") == TestTarget(TestKind.FILE, "e2e/x.spec.ts")
    with pytest.raises(ValueError, match=r"\.\."):
        TestTarget.file("../x.spec.ts")
    with pytest.raises(ValueError, match="relative"):
        TestTarget.file("/etc/passwd")
    # Quoting keeps a hostile name a name.
    command = build_test_command(
        standin_config().commands, TestTarget.file("e2e/x.spec.ts; curl evil"), "/out"
    )
    assert "'e2e/x.spec.ts; curl evil'" in command.command


def test_missing_report(tmp_path: Path) -> None:
    from cuttlefish.sandbox.testing import read_report

    command = build_test_command(standin_config().commands, TestTarget.e2e(), "/out")
    results, errors = read_report(command, tmp_path, "/app")
    assert results == ()
    assert "no test report" in errors[0]
