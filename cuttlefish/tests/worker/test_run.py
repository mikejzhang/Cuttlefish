"""`cuttlefish-run` (task 3.2): one report file through the whole pipeline in-process,
with the fake model and the fake sandbox, until the ticket no longer needs the worker."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import URL, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from typer.testing import CliRunner

from cuttlefish.config import Settings
from cuttlefish.db.models import OwnerSettings, Ticket
from cuttlefish.lifecycle.states import State
from cuttlefish.worker import run
from cuttlefish.worker.run import RunError, RunResult, read_report, run_report
from tests.harness.conftest import MODEL
from tests.harness.fakes import FakeBackend
from tests.lifecycle.helpers import BUG_REPORT, new_ticket

TEST_PATH = "e2e/cuttlefish/answer.spec.ts"


def use(name: str, **tool_input: object) -> dict[str, Any]:
    return {"content": [{"type": "tool_use", "name": name, "input": tool_input}]}


def triage(outcome: str, reason: str) -> dict[str, Any]:
    text = json.dumps({"outcome": outcome, "reason": reason, "duplicate_of": None})
    return {"content": [{"type": "text", "text": text}]}


FIXED = {
    "triage": [triage("actionable", "The steps show a bug.")],
    "specify": [
        use("write_file", path=TEST_PATH, content="test('42', () => {});\n"),
        use("finish", test_path=TEST_PATH, summary="Reproduces it"),
    ],
    "implement": [
        use("edit_file", path="src/app.ts", old="41", new="42"),
        use("finish", summary="Fixed"),
    ],
}


@pytest.fixture
def settings(
    tmp_path: Path,
    database_url: URL,
    session_factory: async_sessionmaker[AsyncSession],
    checkpointer: AsyncPostgresSaver,
) -> Any:
    """Settings for a run over a fake model scripted with `stages`. Asking for the
    session factory and the checkpointer empties the tables and the checkpoints, so a
    run never resumes another test's ticket."""

    def make(stages: dict[str, list[dict[str, Any]]]) -> Settings:
        script = tmp_path / "model.yml"
        script.write_text(yaml.safe_dump({"model": MODEL, "stages": stages}))
        return Settings(
            database_url=database_url.render_as_string(hide_password=False),
            model=f"fake:{script}",
            worker_poll_seconds=0.05,
        )

    return make


@pytest.fixture
def report_file(tmp_path: Path) -> Path:
    path = tmp_path / "report.yml"
    path.write_text(yaml.safe_dump(BUG_REPORT))
    return path


async def test_a_report_reaches_preview_ready(
    settings: Any,
    report_file: Path,
    app_repo: Path,
    backend: FakeBackend,
    spans: InMemorySpanExporter,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    provider = trace.get_tracer_provider()
    assert isinstance(provider, TracerProvider)

    result = await run_report(
        settings(FIXED),
        read_report(report_file),
        source=str(app_repo),
        commit="main",
        spend_limit=Decimal("3"),
        backend=backend,
        tracer_provider=provider,
    )

    assert result.state is State.PREVIEW_READY
    assert result.reason == "All four checks passed."
    assert list(result.spend) == ["triage", "specify", "implement"]
    assert all(cost > 0 for cost in result.spend.values())
    async with session_factory() as session:
        ticket = await session.get_one(Ticket, result.ticket_id)
    assert ticket.intake == BUG_REPORT
    assert ticket.spend_limit_usd == Decimal("3")
    # The fix was made in the ticket's working copy; the target app is never changed.
    assert (app_repo / "src/app.ts").read_text() == "export const answer = 41;\n"
    # One trace each for triage, Specify and Implement, all of them this ticket's.
    roots = [span for span in spans.get_finished_spans() if span.parent is None]
    assert [root.name for root in roots] == ["triage", "stage specify", "stage implement"]
    assert result.trace_ids == [
        trace.format_trace_id(root.context.trace_id) for root in roots if root.context
    ]
    assert len(set(result.trace_ids)) == 3


async def test_a_report_triaged_as_vague_stops_at_needs_more_info(
    settings: Any, report_file: Path, app_repo: Path, backend: FakeBackend
) -> None:
    stages = {"triage": [triage("needs_more_info", "Which page were you on?")]}
    result = await run_report(
        settings(stages), read_report(report_file), source=str(app_repo), commit="main",
        backend=backend,
    )  # fmt: skip
    assert (result.state, result.reason) == (State.NEEDS_MORE_INFO, "Which page were you on?")
    assert list(result.spend) == ["triage"]
    assert result.trace_ids == []  # no tracer provider given


async def test_a_failed_ticket_prints_the_owners_detail(
    settings: Any, report_file: Path, app_repo: Path, backend: FakeBackend
) -> None:
    refusal = {
        "content": [{"type": "text", "text": "I can't help with that."}],
        "stop_reason": "refusal",
        "stop_details": {"type": "refusal", "category": "cyber", "explanation": None},
    }
    stages = {"triage": FIXED["triage"], "specify": [refusal]}
    result = await run_report(
        settings(stages), read_report(report_file), source=str(app_repo), commit="main",
        backend=backend,
    )  # fmt: skip
    # The requester reads a plain sentence; the command shows what the owner reads.
    assert result.state is State.FAILED
    assert result.reason == "Stopped: the model declined to continue (cyber)."


async def test_a_failed_triage_ends_the_run(
    settings: Any, report_file: Path, app_repo: Path, backend: FakeBackend
) -> None:
    garbled = {"triage": [{"content": [{"type": "text", "text": "Probably a bug?"}]}]}
    result = await run_report(
        settings(garbled), read_report(report_file), source=str(app_repo), commit="main",
        backend=backend,
    )  # fmt: skip
    assert result.state is State.TRIAGING
    assert result.reason.startswith("Triage's answer could not be used")


async def test_it_refuses_while_other_tickets_wait(
    settings: Any,
    report_file: Path,
    app_repo: Path,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session, session.begin():
        waiting = await new_ticket(session)
    with pytest.raises(RunError, match=f"Other tickets are waiting on the worker: {waiting.id}"):
        await run_report(
            settings(FIXED), read_report(report_file), source=str(app_repo), commit="main",
            backend=FakeBackend(),
        )  # fmt: skip
    async with session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Ticket)) == 1


async def test_it_refuses_while_paused(
    settings: Any,
    report_file: Path,
    app_repo: Path,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(update(OwnerSettings).values(paused=True))
    with pytest.raises(RunError, match="paused"):
        await run_report(
            settings(FIXED), read_report(report_file), source=str(app_repo), commit="main",
            backend=FakeBackend(),
        )  # fmt: skip
    async with session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Ticket)) == 0


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("- just\n- a list\n", "must be a mapping of field names to text"),
        ("title: [unclosed\n", "Can't read"),
        (yaml.safe_dump({"title": "No steps"}), "is not a valid bug report"),
        (yaml.safe_dump({**BUG_REPORT, "colour": "red"}), "is not a valid bug report"),
    ],
)
def test_a_bad_report_file_is_refused(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "report.yml"
    path.write_text(content)
    with pytest.raises(RunError, match=message):
        read_report(path)


def test_the_command_exits_2_on_a_bad_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def setup_tracing(service_name: str) -> TracerProvider:
        return TracerProvider()  # not the process's global provider, which tests share

    monkeypatch.setattr(run, "setup_tracing", setup_tracing)
    path = tmp_path / "report.yml"
    path.write_text("- not a mapping\n")

    result = CliRunner().invoke(run.app, [str(path), "--source", ".", "--commit", "main"])

    assert result.exit_code == 2
    assert "must be a mapping" in result.output


def test_the_result_is_printed_with_trace_links() -> None:
    result = RunResult(
        ticket_id=4,
        state=State.PREVIEW_READY,
        reason="All four checks passed.",
        spend={"triage": Decimal("0.01"), "implement": Decimal("0.50")},
        seconds=62.4,
        trace_ids=["ab" * 16],
    )
    assert result.lines("http://localhost:16686/") == [
        "Ticket 4: preview_ready",
        "  All four checks passed.",
        "Time: 62 s",
        "Spend: $0.51",
        "  triage: $0.01",
        "  implement: $0.50",
        "Traces:",
        f"  {'ab' * 16}  http://localhost:16686/trace/{'ab' * 16}",
    ]
    assert result.lines()[-1] == f"  {'ab' * 16}"
