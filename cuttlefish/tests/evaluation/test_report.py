"""The report keeps one format (spec 10: comparable run to run). A fixed report is
rendered and compared with a golden Markdown file; the JSON round-trips. If the format
changes on purpose, bump FORMAT_VERSION and regenerate the golden file:

    uv run python -m tests.evaluation.test_report
"""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from cuttlefish.evaluation.report import (
    FORMAT_VERSION,
    AgentRow,
    ControlRow,
    Header,
    NotRun,
    Report,
    Score,
    TriageRow,
    build_report,
    render_markdown,
    write_report,
)

GOLDEN = Path(__file__).parent / "data" / "report.golden.md"


def score(*, referee: bool = True, regression: bool = True, lines: int = 2) -> Score:
    return Score(
        referee_passed=referee,
        regression_passed=regression,
        suite_passed=True,
        lint_and_types_passed=True,
        files_changed=1,
        lines_changed=lines,
        within_2x=lines <= 4,
    )


def agent(bug: str, repeat: int, *, fixed: bool, cost: str, seconds: float | None) -> AgentRow:
    return AgentRow(
        bug_id=bug,
        repeat=repeat,
        ticket_id=repeat * 10,
        final_state="preview_ready" if seconds is not None else "failed",
        reached_preview=seconds is not None,
        fixed=fixed,
        score=score(referee=fixed) if seconds is not None else None,
        specified=fixed,
        escalated=False,
        cost_usd=Decimal(cost),
        seconds_to_preview=seconds,
        note="" if seconds is not None else "attempt limit | reached",
    )


def sample_report() -> Report:
    header = Header(
        run_id="abc123",
        tier="smoke",
        model="anthropic:claude-sonnet-5-5",
        target_app_repository="git@github.com:example/standin.git",
        target_app_commit="c64f86a13edb1bf1f0bc04be186834fcf15e75e2",
        started_at=datetime(2026, 12, 26, 9, 0, tzinfo=UTC),
        finished_at=datetime(2026, 12, 26, 9, 42, 7, tzinfo=UTC),
        bugs=("bug-a", "bug-b"),
        repeats=2,
        control=True,
        spend_cap_usd=Decimal(10),
    )
    return build_report(
        header,
        [
            agent("bug-a", 1, fixed=True, cost="0.40", seconds=300),
            agent("bug-a", 2, fixed=True, cost="0.60", seconds=420),
            agent("bug-b", 1, fixed=True, cost="0.90", seconds=610),
            agent("bug-b", 2, fixed=False, cost="2.00", seconds=None),
        ],
        [
            ControlRow(
                bug_id="bug-a",
                repeat=1,
                fixed=True,
                score=score(lines=12),
                cost_usd=Decimal("0.05"),
            ),
            ControlRow(
                bug_id="bug-a",
                repeat=2,
                fixed=False,
                score=score(referee=False),
                cost_usd=Decimal("0.05"),
            ),
            ControlRow(
                bug_id="bug-b",
                repeat=1,
                fixed=False,
                score=None,
                cost_usd=Decimal("0.04"),
                note="unusable answer",
            ),
            ControlRow(
                bug_id="bug-b",
                repeat=2,
                fixed=False,
                score=score(referee=False, regression=False),
                cost_usd=Decimal("0.05"),
            ),
        ],
        [
            TriageRow(
                request_id="01",
                expected="actionable",
                actual="actionable",
                correct=True,
                reason="A bug.",
            ),
            TriageRow(
                request_id="02",
                expected="out_of_scope",
                actual="actionable",
                correct=False,
                reason="Looks like a bug.",
            ),
        ],
        [
            NotRun(
                bug_id="bug-c",
                repeat=1,
                why="spend cap: $10.00 left would not cover a ticket's $2.00 limit",
            )
        ],
        triage_cost_usd=Decimal("0.03"),
    )


def test_the_markdown_matches_the_golden_file() -> None:
    assert render_markdown(sample_report()) == GOLDEN.read_text(encoding="utf-8")


def test_metrics_are_computed_as_spec_10_defines_them() -> None:
    report = sample_report()
    values = {(m.key, m.arm): m for m in report.metrics}

    assert values["fix_rate", "cuttlefish"].value == 0.75
    assert (
        values["fix_rate", "cuttlefish"].repeat_min,
        values["fix_rate", "cuttlefish"].repeat_max,
    ) == (0.5, 1.0)
    assert values["fix_rate", "control"].value == 0.25
    # Of the three control changes scored, one failed a regression test.
    assert values["regression_rate", "control"].value == 1 / 3
    # The control's one fix changed 12 lines against a true fix of 2.
    assert values["change_size_within_2x", "control"].value == 0.0
    assert values["median_cost_usd", "cuttlefish"].value == 0.6
    assert values["median_seconds_to_preview", "cuttlefish"].value == 420
    assert values["triage_accuracy", "triage"].value == 0.5
    assert report.total_cost_usd == Decimal("4.12")  # both arms, and the triage set
    assert not values["escalation_recall", "cuttlefish"].measured


def test_the_json_round_trips_and_names_its_format(tmp_path: Path) -> None:
    report = sample_report()

    json_path, md_path = write_report(report, tmp_path / "reports")

    assert json_path.name == "20261226T090000Z-smoke.json"
    assert md_path.name == "20261226T090000Z-smoke.md"
    loaded = Report.model_validate_json(json_path.read_text())
    assert loaded == report
    assert loaded.format_version == FORMAT_VERSION


if __name__ == "__main__":
    GOLDEN.write_text(render_markdown(sample_report()), encoding="utf-8")
    print(f"Wrote {GOLDEN}")
