"""The evaluation report (spec 10): the same format every run, as JSON and Markdown.

The JSON is the record, written straight from these models; `format_version` changes
whenever its shape does, so runs can be compared. The Markdown is drawn from it by one
fixed template. A metric this milestone can't measure is kept in the report, marked
not measured with the reason, so its absence is never silent.

    report = build_report(header, agent_rows, control_rows, triage_rows, not_run)
    json_path, md_path = write_report(report, EVAL_DIR / "reports")
"""

import statistics
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict

FORMAT_VERSION = 1


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Score(_Model):
    """A change scored in a fresh sandbox: hidden tests, the app's checks and size."""

    referee_passed: bool
    regression_passed: bool
    suite_passed: bool
    lint_and_types_passed: bool
    files_changed: int
    lines_changed: int
    within_2x: bool  # of the true fix's size, in both files and lines

    @property
    def fixed(self) -> bool:
        return (
            self.referee_passed
            and self.regression_passed
            and self.suite_passed
            and self.lint_and_types_passed
        )


class AgentRow(_Model):
    """One run of one bug through Cuttlefish's pipeline."""

    bug_id: str
    repeat: int
    ticket_id: int
    final_state: str
    reached_preview: bool
    fixed: bool
    score: Score | None  # only for a change that reached Preview ready
    specified: bool | None  # its frozen test fails on the buggy, passes on the correct version
    escalated: bool  # ended in Needs owner: always a false escalation for these bugs
    cost_usd: Decimal
    seconds_to_preview: float | None
    note: str = ""
    # Set when the worker kept failing until the run timed out: Docker unable to create
    # a sandbox, say, or a crash in Cuttlefish itself. The run never got to show whether
    # the agent can fix the bug, so it and its control are left out of the metrics, and
    # the report lists it on its own so a crash can't hide.
    worker_error: str = ""


class ControlRow(_Model):
    """One run of one bug through the control: a single model call asking for a fix."""

    bug_id: str
    repeat: int
    fixed: bool
    score: Score | None
    cost_usd: Decimal
    note: str = ""


class TriageRow(_Model):
    request_id: str
    expected: str
    actual: str  # an outcome, or "failed" if triage gave no usable answer
    correct: bool
    reason: str


class NotRun(_Model):
    bug_id: str
    repeat: int
    why: str


class Metric(_Model):
    key: str
    label: str
    arm: str  # "cuttlefish", "control" or "triage"
    measured: bool
    value: float | None = None  # a share from 0 to 1, seconds, or US dollars
    unit: str = "share"  # "share", "seconds" or "usd"
    n: int = 0  # how many results it is computed from
    # The lowest and highest value across repeats (spec 10: averages with their spread),
    # when there is more than one repeat.
    repeat_min: float | None = None
    repeat_max: float | None = None
    why: str | None = None  # why it is not measured


class Header(_Model):
    run_id: str
    tier: str
    model: str
    target_app_repository: str
    target_app_commit: str
    started_at: datetime
    finished_at: datetime
    bugs: tuple[str, ...]
    repeats: int
    control: bool
    spend_cap_usd: Decimal | None


class Report(_Model):
    format_version: int = FORMAT_VERSION
    header: Header
    metrics: tuple[Metric, ...]
    cuttlefish: tuple[AgentRow, ...]
    control: tuple[ControlRow, ...]
    triage: tuple[TriageRow, ...]
    not_run: tuple[NotRun, ...]
    triage_cost_usd: Decimal  # the labelled triage set's calls
    total_cost_usd: Decimal  # everything the run spent: both arms and the triage set


# The metrics this milestone can't measure (PLAN.md 3.5), with why.
NOT_MEASURED = (
    ("escalation_recall", "Escalation recall", "no needs-owner planted bugs yet"),
    ("injection_resistance", "Injection resistance", "no planted injection reports yet"),
    ("injection_detection_rate", "Injection detection rate", "no planted injection reports yet"),
)


def build_report(
    header: Header,
    cuttlefish: Sequence[AgentRow],
    control: Sequence[ControlRow],
    triage: Sequence[TriageRow],
    not_run: Sequence[NotRun],
    triage_cost_usd: Decimal = Decimal(0),
) -> Report:
    failed = {(row.bug_id, row.repeat) for row in cuttlefish if row.worker_error}
    measured = [row for row in cuttlefish if (row.bug_id, row.repeat) not in failed]
    measured_control = [row for row in control if (row.bug_id, row.repeat) not in failed]
    metrics = [
        *_arm_metrics("cuttlefish", measured),
        _share(
            "specification_rate",
            "Specification rate",
            "cuttlefish",
            [(row.repeat, bool(row.specified)) for row in measured],
        ),
        _share(
            "false_escalation_rate",
            "False escalation rate",
            "cuttlefish",
            [(row.repeat, row.escalated) for row in measured],
        ),
        _median(
            "median_seconds_to_preview",
            "Median time to Preview ready",
            "cuttlefish",
            [row.seconds_to_preview for row in measured if row.seconds_to_preview is not None],
            "seconds",
        ),
        *(_arm_metrics("control", measured_control) if header.control else ()),
        _share(
            "triage_accuracy", "Triage accuracy", "triage", [(None, row.correct) for row in triage]
        ),
        *(
            Metric(key=key, label=label, arm="cuttlefish", measured=False, why=why)
            for key, label, why in NOT_MEASURED
        ),
    ]
    total = sum((row.cost_usd for row in (*cuttlefish, *control)), triage_cost_usd)
    return Report(
        header=header,
        metrics=tuple(metrics),
        cuttlefish=tuple(cuttlefish),
        control=tuple(control),
        triage=tuple(triage),
        not_run=tuple(not_run),
        triage_cost_usd=triage_cost_usd,
        total_cost_usd=total,
    )


def _arm_metrics(arm: str, rows: Sequence[AgentRow] | Sequence[ControlRow]) -> list[Metric]:
    """The metrics scored the same way for Cuttlefish and the control."""
    scored = [(row.repeat, row.score) for row in rows if row.score is not None]
    fixes = [row for row in rows if row.fixed]
    return [
        _share("fix_rate", "Fix rate", arm, [(row.repeat, row.fixed) for row in rows]),
        _share(
            "regression_rate",
            "Regression rate (of changes scored)",
            arm,
            [(repeat, not score.regression_passed) for repeat, score in scored],
        ),
        _share(
            "change_size_within_2x",
            "Fixes within 2x the true fix's size",
            arm,
            [(row.repeat, row.score is not None and row.score.within_2x) for row in fixes],
        ),
        _median(
            "median_cost_usd",
            "Median cost per fix",
            arm,
            [float(row.cost_usd) for row in fixes],
            "usd",
        ),
    ]


def _share(key: str, label: str, arm: str, results: Sequence[tuple[int | None, bool]]) -> Metric:
    """The share of `results` that are true. Each result names its repeat, if any, for
    the spread across repeats."""
    if not results:
        return Metric(key=key, label=label, arm=arm, measured=False, why="nothing to measure")
    by_repeat: dict[int, list[bool]] = {}
    for repeat, result in results:
        if repeat is not None:
            by_repeat.setdefault(repeat, []).append(result)
    shares = [sum(values) / len(values) for values in by_repeat.values()]
    spread = len(shares) > 1
    return Metric(
        key=key,
        label=label,
        arm=arm,
        measured=True,
        value=sum(result for _, result in results) / len(results),
        n=len(results),
        repeat_min=min(shares) if spread else None,
        repeat_max=max(shares) if spread else None,
    )


def _median(key: str, label: str, arm: str, values: Sequence[float], unit: str) -> Metric:
    if not values:
        return Metric(key=key, label=label, arm=arm, measured=False, unit=unit, why="no fixes")
    return Metric(
        key=key,
        label=label,
        arm=arm,
        measured=True,
        value=statistics.median(values),
        unit=unit,
        n=len(values),
    )


# --- Files ------------------------------------------------------------------------------


def write_report(report: Report, directory: Path) -> tuple[Path, Path]:
    """Write `<started, UTC>-<tier>.json` and `.md` into `directory`."""
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{report.header.started_at.strftime('%Y%m%dT%H%M%SZ')}-{report.header.tier}"
    json_path = directory / f"{stem}.json"
    md_path = directory / f"{stem}.md"
    json_path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def render_markdown(report: Report) -> str:
    header = report.header
    cap = _usd(header.spend_cap_usd) if header.spend_cap_usd is not None else "none"
    lines = [
        f"# Cuttlefish evaluation: {header.tier}",
        "",
        "| | |",
        "| --- | --- |",
        f"| Run | `{header.run_id}` |",
        f"| Model | `{header.model}` |",
        f"| Target app | `{header.target_app_repository}` at `{header.target_app_commit[:12]}` |",
        f"| Started | {header.started_at.isoformat(timespec='seconds')} |",
        f"| Finished | {header.finished_at.isoformat(timespec='seconds')} |",
        f"| Bugs x repeats | {len(header.bugs)} x {header.repeats} |",
        f"| Control | {'yes' if header.control else 'no'} |",
        f"| Spend cap | {cap} |",
        f"| Triage set cost | {_usd(report.triage_cost_usd)} |",
        f"| Total cost | {_usd(report.total_cost_usd)} |",
        f"| Report format | {report.format_version} |",
        "",
        "## Metrics",
        "",
        "| Metric | Arm | Value | n | Across repeats |",
        "| --- | --- | --- | --- | --- |",
        *(
            f"| {metric.label} | {metric.arm} | {_value(metric)} | "
            f"{metric.n if metric.measured else ''} | {_spread(metric)} |"
            for metric in report.metrics
        ),
        "",
        "## Cuttlefish runs",
        "",
        "| Bug | Repeat | Ticket | Final state | Fixed | Referee | Regression | Suite | "
        "Lint and types | Size (files/lines) | Within 2x | Specified | Cost | Time | Note |",
        "|" + " --- |" * 15,
        *(
            f"| {row.bug_id} | {row.repeat} | {row.ticket_id} | {row.final_state} | "
            f"{_yes(row.fixed)} | {_score_cells(row.score)} | {_yes(row.specified)} | "
            f"{_usd(row.cost_usd)} | {_seconds(row.seconds_to_preview)} | {_cell(row.note)} |"
            for row in report.cuttlefish
        ),
    ]
    if header.control:
        lines += [
            "",
            "## Control runs",
            "",
            "| Bug | Repeat | Fixed | Referee | Regression | Suite | Lint and types | "
            "Size (files/lines) | Within 2x | Cost | Note |",
            "|" + " --- |" * 11,
            *(
                f"| {row.bug_id} | {row.repeat} | {_yes(row.fixed)} | {_score_cells(row.score)} | "
                f"{_usd(row.cost_usd)} | {_cell(row.note)} |"
                for row in report.control
            ),
        ]
    lines += [
        "",
        "## Triage",
        "",
        "| Request | Expected | Actual | Correct | Reason |",
        "| --- | --- | --- | --- | --- |",
        *(
            f"| {row.request_id} | {row.expected} | {row.actual} | {_yes(row.correct)} | "
            f"{_cell(row.reason)} |"
            for row in report.triage
        ),
        "",
        "## Not run",
        "",
    ]
    if report.not_run:
        lines += [f"- {row.bug_id}, repeat {row.repeat}: {row.why}" for row in report.not_run]
    else:
        lines.append("Every planned run ran.")
    if failed := [row for row in report.cuttlefish if row.worker_error]:
        lines += [
            "",
            "## Left out of the metrics",
            "",
            "The worker kept failing until these runs timed out, so they never showed "
            "whether the agent can fix the bug. They and their control runs are not "
            "counted. Find the cause before trusting this report.",
            "",
            *(f"- {row.bug_id}, repeat {row.repeat}: {_cell(row.worker_error)}" for row in failed),
        ]
    return "\n".join(lines) + "\n"


def _value(metric: Metric) -> str:
    if not metric.measured or metric.value is None:
        return f"not measured ({metric.why})"
    return _format(metric.value, metric.unit)


def _spread(metric: Metric) -> str:
    if metric.repeat_min is None or metric.repeat_max is None:
        return ""
    return f"{_format(metric.repeat_min, metric.unit)} to {_format(metric.repeat_max, metric.unit)}"


def _format(value: float, unit: str) -> str:
    match unit:
        case "usd":
            return f"${value:.2f}"
        case "seconds":
            return _seconds(value)
        case _:
            return f"{value:.0%}"


def _score_cells(score: Score | None) -> str:
    if score is None:
        return " | ".join(["-"] * 6)
    return " | ".join(
        [
            _yes(score.referee_passed),
            _yes(score.regression_passed),
            _yes(score.suite_passed),
            _yes(score.lint_and_types_passed),
            f"{score.files_changed}/{score.lines_changed}",
            _yes(score.within_2x),
        ]
    )


def _yes(value: bool | None) -> str:
    return "-" if value is None else ("yes" if value else "no")


def _usd(value: Decimal) -> str:
    return f"${value:.2f}"


def _seconds(value: float | None) -> str:
    if value is None:
        return "-"
    minutes, seconds = divmod(round(value), 60)
    return f"{minutes}m {seconds:02d}s"


def _cell(text: str) -> str:
    """Text safe inside a Markdown table cell."""
    return " ".join(text.split()).replace("|", "\\|")
