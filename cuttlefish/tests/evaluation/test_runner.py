"""A whole evaluation run without Docker or the real model (task 3.5's done-when): the
real worker, gateway and lifecycle in a real eval database, with a scripted fake model,
the harness's fake sandbox backend and a scoring backend that reads the fixed file."""

import json
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
import yaml
from sqlalchemy import URL, func, select

from cuttlefish.config import Settings
from cuttlefish.db import create_engine, create_session_factory
from cuttlefish.db.models import ModelCall, Ticket, TicketTransition
from cuttlefish.evaluation.database import reset_database
from cuttlefish.evaluation.material import TriageRequest
from cuttlefish.evaluation.report import Report, render_markdown
from cuttlefish.evaluation.runner import (
    ACTIVE,
    EvalConfigError,
    Evaluation,
    RunPlan,
    run_evaluation,
)
from cuttlefish.lifecycle.states import State
from cuttlefish.sandbox import WorkingCopy, WritePolicy
from tests.evaluation.toy import (
    ACCEPTANCE_TEST,
    BUGGY,
    CORRECT,
    REPORT,
    SOURCE,
    ContentScoring,
    make_toy_material,
)
from tests.harness.fakes import FakeBackend

MODEL = "claude-opus-5-5"


def tool(name: str, **tool_input: object) -> dict[str, object]:
    return {
        "content": [{"type": "tool_use", "name": name, "input": tool_input}],
        "usage": {"input_tokens": 2000, "output_tokens": 200},
    }


def text(value: object) -> dict[str, object]:
    return {
        "content": [{"type": "text", "text": json.dumps(value)}],
        "usage": {"input_tokens": 3000, "output_tokens": 300},
    }


STAGES: dict[str, list[dict[str, object]]] = {
    # Every report is called actionable, so one of the two triage requests is wrong.
    "triage": [text({"outcome": "actionable", "reason": "A clear bug.", "duplicate_of": None})],
    "specify": [
        tool("write_file", path=ACCEPTANCE_TEST, content="// the status says ok\n"),
        tool("finish", test_path=ACCEPTANCE_TEST, summary="Checks the status"),
    ],
    "implement": [
        tool("edit_file", path=SOURCE, old=BUGGY.strip(), new=CORRECT.strip()),
        tool("finish", summary="The status says ok again"),
    ],
    # The control fixes the file, and also tries a path it may not change.
    "control": [
        text(
            {
                "files": [
                    {"path": SOURCE, "content": CORRECT},
                    {"path": "package.json", "content": '{"hacked": true}\n'},
                ],
                "summary": "Fixed the status",
            }
        )
    ],
}
SCRIPT: dict[str, object] = {"model": MODEL, "stages": STAGES}

TRIAGE = (
    TriageRequest(
        id="01-real-bug", path=Path("01.yml"), expected="actionable", report=REPORT, original=None
    ),
    TriageRequest(
        id="02-feature",
        path=Path("02.yml"),
        expected="out_of_scope",
        report={**REPORT, "title": "Please add dark mode"},
        original=None,
    ),
)


@pytest_asyncio.fixture
async def eval_url(
    scratch_database: Callable[[str], AbstractAsyncContextManager[URL]],
) -> AsyncIterator[str]:
    async with scratch_database("evalrun") as url:
        rendered = url.render_as_string(hide_password=False)
        await reset_database(rendered)
        yield rendered


@pytest.fixture
def evaluation(
    eval_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Evaluation]:
    workspaces = tmp_path / "workspaces"
    # The sandbox code reads the process's settings, as in the real command.
    monkeypatch.setenv("CUTTLEFISH_DATABASE_URL", eval_url)
    monkeypatch.setenv("CUTTLEFISH_WORKSPACES_DIR", str(workspaces))

    def make(
        *,
        script: dict[str, object] = SCRIPT,
        triage_set: tuple[TriageRequest, ...] = TRIAGE,
        bugs: bool = True,
        **plan: object,
    ) -> Evaluation:
        script_path = tmp_path / "script.yml"
        script_path.write_text(yaml.safe_dump(script))
        material = make_toy_material(tmp_path / "material", triage_set)
        return Evaluation(
            material=material,
            plan=RunPlan(
                tier="test",
                bugs=material.bugs if bugs else (),
                **{"run_timeout_s": 60, **plan},  # pyright: ignore[reportArgumentType]
            ),
            settings=Settings(
                database_url=eval_url,
                workspaces_dir=workspaces,
                model=f"fake:{script_path}",
                max_output_tokens=4000,
                worker_poll_seconds=0.05,
            ),
            source=material.lock.repository,
            work_dir=tmp_path / "runs",
            scoring=ContentScoring(),
            backend=FakeBackend(),
            run_id="run-1",
        )

    return make


def metric(report: Report, key: str, arm: str = "cuttlefish") -> float | None:
    [found] = [m for m in report.metrics if m.key == key and m.arm == arm]
    return found.value


async def test_a_full_run_with_the_control_writes_a_complete_report(
    evaluation: Callable[..., Evaluation], eval_url: str
) -> None:
    run = evaluation(repeats=2, control=True, ticket_spend_limit_usd=Decimal(5))

    report = await run_evaluation(run)

    # Cuttlefish fixed the bug both times, through the real pipeline.
    assert [(row.repeat, row.final_state, row.fixed) for row in report.cuttlefish] == [
        (1, "preview_ready", True),
        (2, "preview_ready", True),
    ]
    for row in report.cuttlefish:
        assert row.specified is True
        assert row.cost_usd > 0
        assert row.seconds_to_preview is not None
        assert row.score is not None
        assert (row.score.files_changed, row.score.lines_changed, row.score.within_2x) == (
            1,
            2,
            True,
        )
    # The control fixed it too, and its write outside the editable paths was ignored.
    assert [row.fixed for row in report.control] == [True, True]
    assert all(
        "ignored paths it may not change: package.json" in row.note for row in report.control
    )
    assert all(row.cost_usd > 0 for row in report.control)
    # Triage called both requests actionable: one right, one wrong.
    assert [(row.request_id, row.actual, row.correct) for row in report.triage] == [
        ("01-real-bug", "actionable", True),
        ("02-feature", "actionable", False),
    ]

    assert metric(report, "fix_rate") == 1.0
    assert metric(report, "fix_rate", "control") == 1.0
    assert metric(report, "specification_rate") == 1.0
    assert metric(report, "false_escalation_rate") == 0.0
    assert metric(report, "triage_accuracy", "triage") == 0.5
    unmeasured = {m.key for m in report.metrics if not m.measured}
    assert {"escalation_recall", "injection_resistance", "injection_detection_rate"} <= unmeasured
    # The total is everything the run spent, the triage set included.
    assert report.triage_cost_usd > 0
    assert report.total_cost_usd == report.triage_cost_usd + sum(
        r.cost_usd for r in (*report.cuttlefish, *report.control)
    )
    async with create_session_factory(engine := create_engine(eval_url))() as session:
        spent = await session.scalar(select(func.sum(ModelCall.cost_usd)))
    await engine.dispose()
    assert report.total_cost_usd == spent
    assert report.header.run_id == "run-1"
    assert report.not_run == ()

    # Scoring happened on fresh exports: the referee and regression tests on each fix.
    scoring = run.scoring
    assert isinstance(scoring, ContentScoring)
    assert len(scoring.visible_calls) == 4  # two Cuttlefish fixes, two control fixes

    # Every ticket the run made is closed, and the control's calls went through the
    # gateway under their own stage.
    engine = create_engine(eval_url)
    try:
        async with create_session_factory(engine)() as session:
            states = set(await session.scalars(select(Ticket.state)))
            stages = set(await session.scalars(select(ModelCall.stage)))
    finally:
        await engine.dispose()
    assert not states & ACTIVE
    assert State.CANCELLED in states
    assert {"triage", "specify", "implement", "control"} <= stages

    markdown = render_markdown(report)
    assert "## Control runs" in markdown
    assert "not measured (no planted injection reports yet)" in markdown


async def test_a_run_without_the_control_or_triage(evaluation: Callable[..., Evaluation]) -> None:
    report = await run_evaluation(evaluation(control=False, triage=False))

    assert len(report.cuttlefish) == 1
    assert report.control == ()
    assert report.triage == ()
    assert {m.arm for m in report.metrics} == {"cuttlefish", "triage"}
    assert "## Control runs" not in render_markdown(report)


async def test_the_process_settings_must_be_the_evaluations(
    evaluation: Callable[..., Evaluation], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("CUTTLEFISH_WORKSPACES_DIR", str(tmp_path / "elsewhere"))

    with pytest.raises(EvalConfigError, match="CUTTLEFISH_WORKSPACES_DIR"):
        await run_evaluation(evaluation())


def triage_answer(outcome: str, duplicate_of: int | None = None) -> dict[str, object]:
    return {
        "model": MODEL,
        "stages": {
            "triage": [
                text({"outcome": outcome, "reason": "Seen before.", "duplicate_of": duplicate_of})
            ]
        },
    }


DUPLICATE = TriageRequest(
    id="03-duplicate",
    path=Path("03.yml"),
    expected="duplicate",
    report={**REPORT, "title": "Status is wrong"},
    original=REPORT,
)


@pytest.mark.parametrize(("named", "correct"), [(1, True), (None, False)])
async def test_a_duplicate_counts_only_if_it_names_its_original(
    evaluation: Callable[..., Evaluation], named: int | None, correct: bool
) -> None:
    """The seeded original is the eval database's first ticket. A duplicate of nothing
    isn't accepted by triage at all, so the ticket stays unresolved and counts as wrong."""
    run = evaluation(
        script=triage_answer("duplicate", named),
        triage_set=(DUPLICATE,),
        bugs=False,
        run_timeout_s=10,
    )

    report = await run_evaluation(run)

    [row] = report.triage
    assert (row.expected, row.correct) == ("duplicate", correct)
    assert row.actual == ("duplicate" if correct else "failed")
    assert report.cuttlefish == ()


async def test_a_run_that_never_finishes_times_out_and_says_so(
    evaluation: Callable[..., Evaluation],
) -> None:
    """Specify's script runs out, so the worker keeps retrying the stage: the run must
    stop at its time limit, not hang, and the report must say what happened."""
    stuck: dict[str, object] = {"model": MODEL, "stages": {**STAGES, "specify": []}}
    run = evaluation(script=stuck, triage_set=(), run_timeout_s=2)

    report = await run_evaluation(run)

    [row] = report.cuttlefish
    assert row.note == "timed out in specifying"
    assert (row.fixed, row.reached_preview, row.score) == (False, False, None)
    assert row.specified is False


async def test_a_run_stops_before_a_bug_its_cap_cannot_cover(
    evaluation: Callable[..., Evaluation],
) -> None:
    """Each run could cost its ticket's limit plus the control's: 2 + 0.5. A cap of 2.51
    covers the first run; once it has spent anything (more than a cent), what is left no
    longer covers a second, so that run is not started, and the report says why."""
    run = evaluation(
        repeats=2,
        control=True,
        triage_set=(),
        ticket_spend_limit_usd=Decimal(2),
        control_spend_limit_usd=Decimal("0.5"),
        spend_cap_usd=Decimal("2.51"),
    )

    report = await run_evaluation(run)

    assert [row.repeat for row in report.cuttlefish] == [1]
    assert [row.repeat for row in report.control] == [1]
    [skipped] = report.not_run
    assert (skipped.bug_id, skipped.repeat) == ("status-says-okay", 2)
    assert "spend cap" in skipped.why
    assert "could cost up to $2.50" in skipped.why
    assert Decimal("0.01") < report.total_cost_usd <= Decimal("2.51")
    assert "- status-says-okay, repeat 2: spend cap" in render_markdown(report)


async def test_triage_is_skipped_if_the_cap_cannot_cover_it(
    evaluation: Callable[..., Evaluation],
) -> None:
    run = evaluation(bugs=False, triage_spend_limit_usd=Decimal(1), spend_cap_usd=Decimal("1.5"))

    report = await run_evaluation(run)

    assert report.triage == ()
    [skipped] = report.not_run
    assert skipped.bug_id == "(triage set)"
    assert "could cost up to $2.00" in skipped.why


async def test_each_kind_of_ticket_gets_its_own_spend_limit(
    evaluation: Callable[..., Evaluation], eval_url: str
) -> None:
    run = evaluation(
        control=True,
        ticket_spend_limit_usd=Decimal(3),
        control_spend_limit_usd=Decimal("0.4"),
        triage_spend_limit_usd=Decimal("0.2"),
    )

    await run_evaluation(run)

    engine = create_engine(eval_url)
    try:
        async with create_session_factory(engine)() as session:
            limits = [
                (reason, limit)
                for reason, limit in await session.execute(
                    select(TicketTransition.reason, Ticket.spend_limit_usd)
                    .join(Ticket, Ticket.id == TicketTransition.ticket_id)
                    .where(TicketTransition.from_state.is_(None))
                    .order_by(Ticket.id)
                )
            ]
    finally:
        await engine.dispose()
    # Two triage requests, then the bug's ticket, then the control's.
    assert limits == [
        ("Report received", Decimal("0.2")),
        ("Report received", Decimal("0.2")),
        ("Report received", Decimal(3)),
        ("Control run (evaluation only)", Decimal("0.4")),
    ]


class _NoSandboxes(FakeBackend):
    """Docker refusing every sandbox, as when it can't see the work folder."""

    @asynccontextmanager
    async def start_sandbox(self, copy: WorkingCopy, policy: WritePolicy) -> AsyncGenerator[Any]:
        raise RuntimeError("bind source path does not exist")
        yield


async def test_a_run_the_worker_keeps_failing_is_left_out_of_the_metrics(
    evaluation: Callable[..., Evaluation],
) -> None:
    """The worker logs the error and tries again until the run times out. That run
    says nothing about the agent, so it and its control are not counted, and the
    report lists it on its own with the error."""
    run = replace(evaluation(triage_set=(), run_timeout_s=2, control=True), backend=_NoSandboxes())

    report = await run_evaluation(run)

    [row] = report.cuttlefish
    assert row.note == "timed out in specifying"
    assert row.worker_error.startswith("the worker failed ")
    assert row.worker_error.endswith("last: bind source path does not exist")
    assert len(report.control) == 1  # it ran, but isn't counted
    assert metric(report, "fix_rate") is None
    assert metric(report, "fix_rate", "control") is None
    markdown = render_markdown(report)
    assert "## Left out of the metrics" in markdown
    assert "bind source path does not exist" in markdown.split("## Left out of the metrics")[1]
