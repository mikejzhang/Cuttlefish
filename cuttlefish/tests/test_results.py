"""Comparing test runs' JUnit reports (tests/results.py)."""

from pathlib import Path

import pytest

from tests.results import Run, compare, explain_rerun, main, read_report

REPORT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
<testcase classname="tests.test_a" name="test_passes" />
<testcase classname="tests.test_a" name="test_fails"><failure message="no" /></testcase>
<testcase classname="tests.test_a" name="test_skips"><skipped message="later" /></testcase>
<testcase classname="tests.test_a" name="test_x[1]" />
<testcase classname="tests.test_a" name="test_x[1]"><error message="teardown" /></testcase>
</testsuite></testsuites>
"""


def report(tmp_path: Path, name: str, cases: dict[str, str]) -> Path:
    """A report with one test per entry: test name -> passed, failed or skipped."""
    children = {"passed": "", "failed": "<failure />", "skipped": "<skipped />"}
    body = "".join(
        f'<testcase classname="tests.t" name="{test}">{children[result]}</testcase>'
        for test, result in cases.items()
    )
    path = tmp_path / name
    path.write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>")
    return path


def test_each_outcome_is_read_and_the_worse_of_two_reports_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "report.xml"
    path.write_text(REPORT)
    assert read_report(path).outcomes == {
        "tests.test_a::test_passes": "passed",
        "tests.test_a::test_fails": "failed",
        "tests.test_a::test_skips": "skipped",
        "tests.test_a::test_x[1]": "error",
    }


def test_runs_that_agree_have_no_problems() -> None:
    outcomes = {"t::a": "passed", "t::b": "skipped"}
    assert compare([Run("one", outcomes), Run("four", dict(outcomes))]) == []


def test_a_test_that_passes_in_only_one_run_is_reported() -> None:
    problems = compare([Run("one", {"t::a": "passed"}), Run("four", {"t::a": "failed"})])
    assert len(problems) == 1
    assert "one: passed, four: failed" in problems[0]
    assert "depends on other tests" in problems[0]


def test_a_test_that_fails_in_every_run_is_reported_as_a_likely_bug() -> None:
    problems = compare([Run("one", {"t::a": "failed"}), Run("four", {"t::a": "failed"})])
    assert len(problems) == 1
    assert "probably a real bug" in problems[0]


def test_a_skip_in_only_one_run_is_a_difference() -> None:
    problems = compare([Run("one", {"t::a": "skipped"}), Run("four", {"t::a": "passed"})])
    assert len(problems) == 1


def test_a_test_missing_from_a_run_is_reported() -> None:
    problems = compare([Run("one", {"t::a": "passed", "t::b": "passed"}), Run("four", {})])
    assert "four: no tests ran" in problems
    assert any("one: passed, four: missing" in problem for problem in problems)


def test_a_rerun_tells_a_collision_from_a_bug() -> None:
    first = Run("parallel", {"t::ok": "passed", "t::bug": "failed", "t::race": "error"})
    rerun = Run("alone", {"t::bug": "failed", "t::race": "passed"})
    lines, failed = explain_rerun(first, rerun)
    assert failed
    assert len(lines) == 2
    bug, race = lines  # sorted by test ID
    assert "failed with the others, failed alone: probably a real bug" in bug
    assert "error with the others, passed alone: probably a collision" in race


def test_the_commands_fail_only_when_something_did(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    same = report(tmp_path, "same.xml", {"a": "passed", "b": "skipped"})
    differs = report(tmp_path, "differs.xml", {"a": "failed", "b": "skipped"})
    assert main(["compare", f"one={same}", f"four={same}"]) == 0
    assert main(["compare", f"one={same}", f"four={differs}"]) == 1
    assert "one: passed, four: failed" in capsys.readouterr().out
    # A rerun in which the failure passes still fails the command: the first run failed.
    rerun = report(tmp_path, "rerun.xml", {"a": "passed"})
    assert main(["rerun", str(differs), str(rerun)]) == 1
    assert "passed alone: probably a collision" in capsys.readouterr().out
    assert main(["rerun", str(same), str(rerun)]) == 0
