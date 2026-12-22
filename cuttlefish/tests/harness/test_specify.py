"""`specify_graph` reaches every outcome with the fake model and fake sandbox (task 2.2)."""

from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import ModelCall, Ticket, TimelineEvent
from cuttlefish.harness.loop import user_message
from cuttlefish.harness.specify import specify_graph
from cuttlefish.harness.stage import StageContext, StageState
from cuttlefish.sandbox import TestTarget, WorkingCopy, WritePolicy
from tests.harness.conftest import Contexts, invoke, reply, tool_use
from tests.harness.fakes import FakeBackend, make_test_run

TEST_PATH = "e2e/cuttlefish/due-date.spec.ts"
TEST_CONTENT = "test('due date is kept', async () => { /* ... */ });\n"

WRITE_TEST = reply(tool_use("write_file", path=TEST_PATH, content=TEST_CONTENT))
FINISH = reply(tool_use("finish", test_path=TEST_PATH, summary="Reproduces the bug"))


async def run(context: StageContext, copy: WorkingCopy) -> StageState:
    start = StageState(
        ticket_id=context.ticket_id,
        messages=[user_message("Write a test for: the due date is lost on save")],
        commit=await copy.head(),
    )
    return await invoke(specify_graph(), start, context)


async def test_a_test_that_fails_on_the_original_ends_the_stage(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    async with contexts(WritePolicy.SPECIFY, [WRITE_TEST, FINISH]) as context:
        state = await run(context, working_copy)

    outcome = state.get("outcome")
    assert outcome is not None
    assert outcome["kind"] == "test_fails_on_original"
    test = outcome.get("test")
    assert test is not None
    assert (test["path"], test["content"], test["failed_on_original"]) == (
        TEST_PATH,
        TEST_CONTENT,
        True,
    )
    [(frozen, at_commit)] = backend.calls.acceptance
    assert frozen.path == TEST_PATH
    assert at_commit == working_copy.base_commit  # run on the original code
    # The step that wrote the test was committed, and the state records that commit.
    assert state["commit"] == await working_copy.head()
    assert state["commit"] != working_copy.base_commit


async def test_a_test_that_passes_on_the_original_gets_another_try(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    backend.script.acceptance_runs.append(make_test_run(TestTarget.file(TEST_PATH), passed=1))
    replies = [WRITE_TEST, FINISH, WRITE_TEST, FINISH]
    async with contexts(WritePolicy.SPECIFY, replies) as context:
        state = await run(context, working_copy)

    outcome = state.get("outcome")
    assert outcome is not None
    assert outcome["kind"] == "test_fails_on_original"
    assert state.get("tries") == 2
    assert [run["failed_on_original"] for run in state.get("tested", [])] == [False, True]
    feedback = [m["content"] for m in state["messages"] if isinstance(m["content"], str)]
    assert any("(try 1 of 3)" in text for text in feedback)


async def test_no_failing_test_within_the_try_limit(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    for _ in range(2):
        backend.script.acceptance_runs.append(make_test_run(TestTarget.file(TEST_PATH), passed=1))
    replies = [WRITE_TEST, FINISH, WRITE_TEST, FINISH]
    async with contexts(WritePolicy.SPECIFY, replies, specify_try_limit=2) as context:
        state = await run(context, working_copy)

    outcome = state.get("outcome")
    assert outcome is not None
    assert outcome["kind"] == "no_failing_test"
    assert outcome["summary"].startswith("No test that fails on the original code after 2 tries")
    assert f"Tried {TEST_PATH}" in outcome["summary"]


async def test_a_test_outside_the_acceptance_folder_is_not_run(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    wrong = reply(tool_use("finish", test_path="tests/app.test.ts", summary="Here"))
    async with contexts(WritePolicy.SPECIFY, [wrong], specify_try_limit=1) as context:
        state = await run(context, working_copy)

    outcome = state.get("outcome")
    assert outcome is not None
    assert outcome["kind"] == "no_failing_test"
    assert backend.calls.acceptance == []


async def test_writing_outside_the_acceptance_folder_is_refused(
    contexts: Contexts, working_copy: WorkingCopy
) -> None:
    sneaky = reply(tool_use("edit_file", path="src/app.ts", old="41", new="42"))
    async with contexts(WritePolicy.SPECIFY, [sneaky, WRITE_TEST, FINISH]) as context:
        state = await run(context, working_copy)

    refusal = state["messages"][2]["content"][0]
    assert refusal["is_error"] is True
    assert "write only under e2e/cuttlefish/" in refusal["content"]
    assert (working_copy.path / "src" / "app.ts").read_text() == "export const answer = 41;\n"
    outcome = state.get("outcome")
    assert outcome is not None
    assert outcome["kind"] == "test_fails_on_original"


async def test_the_turn_limit_ends_a_pass(contexts: Contexts, working_copy: WorkingCopy) -> None:
    look = reply(tool_use("read_file", path="src/app.ts"))
    async with contexts(
        WritePolicy.SPECIFY, [look, look], turn_limit=2, specify_try_limit=1
    ) as context:
        state = await run(context, working_copy)

    outcome = state.get("outcome")
    assert outcome is not None
    assert outcome["kind"] == "no_failing_test"
    assert state.get("tries") == 1
    assert state.get("turns") == 2


async def test_running_out_of_budget_ends_the_stage(
    contexts: Contexts,
    session_factory: async_sessionmaker[AsyncSession],
    working_copy: WorkingCopy,
    ticket_id: int,
) -> None:
    async with session_factory() as session, session.begin():
        await session.execute(
            update(Ticket).where(Ticket.id == ticket_id).values(spend_limit_usd=Decimal("0.01"))
        )
    async with contexts(WritePolicy.SPECIFY, [WRITE_TEST, FINISH]) as context:
        state = await run(context, working_copy)

    outcome = state.get("outcome")
    assert outcome is not None
    assert outcome["kind"] == "out_of_budget"
    async with session_factory() as session:
        assert list(await session.scalars(select(ModelCall))) == []


async def test_tool_runs_are_on_the_timeline(
    contexts: Contexts, session_factory: async_sessionmaker[AsyncSession], working_copy: WorkingCopy
) -> None:
    async with contexts(WritePolicy.SPECIFY, [WRITE_TEST, FINISH]) as context:
        await run(context, working_copy)

    async with session_factory() as session:
        events = list(
            await session.scalars(
                select(TimelineEvent)
                .where(TimelineEvent.kind != "state_changed")
                .order_by(TimelineEvent.id)
            )
        )
    assert [(event.kind, event.message) for event in events] == [
        ("tool_run", f"write_file {TEST_PATH}"),
        ("tool_run", f"finish {TEST_PATH}"),
        ("acceptance_test_run", f"Ran {TEST_PATH} on the original code"),
    ]
    assert events[0].data["stage"] == "specify"
