"""Compare test runs' results, test by test, from pytest's JUnit XML reports.

CI runs the same tests in different ways (one worker, several workers, a fresh random
order each time) and every test should end the same way in each. A test whose outcome
differs depends on which tests ran before it or alongside it.

    python -m tests.results compare "one worker=alone.xml" "4 workers=parallel.xml"
    python -m tests.results rerun parallel.xml alone.xml

`compare` lists every test that didn't pass in every run, with its outcome in each, and
every test missing from a run. It exits 1 if any test failed or differed, or a run has
no tests at all.

`rerun` explains a failed run: the second report is a rerun of only the first's
failures, one at a time. A test that fails alone too is probably a real bug; one that
passes alone probably collided with another test. It exits 1 if the first run had
failures, so it never turns a failed run into a passing one.
"""

import argparse
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

PASSED = "passed"
# Worst first: a test reported twice (a failure, then an error in teardown) keeps the
# worse outcome.
RANK = {"error": 0, "failed": 1, "skipped": 2, PASSED: 3}


@dataclass(frozen=True)
class Run:
    name: str
    outcomes: dict[str, str]  # test ID -> outcome


def outcome(case: ET.Element) -> str:
    if case.find("error") is not None:
        return "error"
    if case.find("failure") is not None:
        return "failed"
    if case.find("skipped") is not None:  # skips and expected failures
        return "skipped"
    return PASSED


def read_report(path: Path, name: str | None = None) -> Run:
    root = ET.parse(path).getroot()  # noqa: S314  # our own pytest's report
    outcomes: dict[str, str] = {}
    for case in root.iter("testcase"):
        test = f"{case.get('classname', '')}::{case.get('name', '')}"
        result = outcome(case)
        if test not in outcomes or RANK[result] < RANK[outcomes[test]]:
            outcomes[test] = result
    return Run(name or path.name, outcomes)


def compare(runs: Sequence[Run]) -> list[str]:
    """Problems found, one line each; empty if every test passed or skipped alike."""
    problems = [f"{run.name}: no tests ran" for run in runs if not run.outcomes]
    tests = sorted({test for run in runs for test in run.outcomes})
    for test in tests:
        seen = [run.outcomes.get(test, "missing") for run in runs]
        if len(set(seen)) == 1 and seen[0] in (PASSED, "skipped"):
            continue
        detail = ", ".join(f"{run.name}: {result}" for run, result in zip(runs, seen, strict=True))
        if len(set(seen)) == 1:
            hint = "the same in every run, so probably a real bug in the code or the test"
        else:
            hint = "differs between runs, so it depends on other tests (order or collision)"
        problems.append(f"{test}\n    {detail}\n    {hint}")
    return problems


def explain_rerun(first: Run, rerun: Run) -> tuple[list[str], bool]:
    """Lines explaining each failure in `first`, and whether `first` had any."""
    failures = sorted(test for test, result in first.outcomes.items() if RANK[result] < 2)
    lines: list[str] = []
    for test in failures:
        alone = rerun.outcomes.get(test, "missing")
        if alone == PASSED:
            hint = "probably a collision with another test"
        elif alone == "missing":
            hint = "it wasn't rerun"
        else:
            hint = "probably a real bug in the code or the test"
        lines.append(f"{test}\n    {first.outcomes[test]} with the others, {alone} alone: {hint}")
    return lines, bool(failures)


def _named(argument: str) -> Run:
    name, _, path = argument.rpartition("=")
    return read_report(Path(path), name or None)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.results", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    compare_command = commands.add_parser("compare", help="compare runs of the same tests")
    compare_command.add_argument("reports", nargs="+", metavar="[NAME=]REPORT")
    rerun_command = commands.add_parser("rerun", help="explain failures with a rerun of them")
    rerun_command.add_argument("first", type=Path)
    rerun_command.add_argument("rerun", type=Path)
    args = parser.parse_args(argv)

    if args.command == "compare":
        runs = [_named(report) for report in args.reports]
        summary = ", ".join(f"{run.name}: {len(run.outcomes)} tests" for run in runs)
        print(f"Compared {summary}.")
        problems = compare(runs)
        for problem in problems:
            print(problem)
        print(f"{len(problems)} problem(s)." if problems else "Every test ended the same way.")
        return 1 if problems else 0

    lines, failed = explain_rerun(read_report(args.first), read_report(args.rerun))
    for line in lines:
        print(line)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
