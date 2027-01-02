"""Re-verifying a real fix on the real stand-in after a new upstream commit (task 4.8).

The fake model fixes the planted bug as in the end-to-end test, the ticket is approved,
and then another change lands upstream. Re-verification moves the fix onto it and runs
all four checks of spec 7.5 again in real Docker sandboxes.

Needs Docker and the pinned stand-in, like the sandbox tests (`pytest -m docker`).
"""

import asyncio

import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings
from cuttlefish.db.models import ApprovedChange, Ticket, TimelineEvent
from cuttlefish.gateway import ModelGateway
from cuttlefish.gateway.fake import FakeModel
from cuttlefish.harness.sandbox import DockerSandboxBackend
from cuttlefish.lifecycle.queue import enqueue
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.sandbox import open_working_copy
from cuttlefish.worker.agent import WorkerDeps, agent_step

# Re-exported so pytest finds them here too.
from tests.e2e.conftest import CORRECT, ROUTE, Planted
from tests.e2e.conftest import (
    _remove_this_runs_sandboxes as _remove_this_runs_sandboxes,  # pyright: ignore[reportPrivateUsage]
)
from tests.e2e.conftest import checkpointer as checkpointer
from tests.e2e.conftest import planted as planted
from tests.e2e.conftest import standin_source as standin_source
from tests.e2e.conftest import workspaces as workspaces
from tests.e2e.test_end_to_end import MODEL, REPORT, SCRIPT, TEST_PATH
from tests.lifecycle.helpers import new_ticket
from tests.sandbox.conftest import run_git

pytestmark = pytest.mark.docker


async def state_of(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> State:
    async with sessions() as session:
        return (await session.get_one(Ticket, ticket_id)).state


async def test_an_approved_fix_is_re_verified_on_a_newer_upstream_commit(
    session_factory: async_sessionmaker[AsyncSession],
    checkpointer: AsyncPostgresSaver,
    planted: Planted,
) -> None:
    async with session_factory() as session, session.begin():
        ticket = await new_ticket(session)
        ticket.intake = REPORT
        ticket = await transition(session, ticket, State.TRIAGING, "Triage", Actor.SYSTEM)
        ticket = await enqueue(session, ticket, Stage.SPECIFY, "Actionable", Actor.SYSTEM)
    ticket_id = ticket.id
    deps = WorkerDeps(
        sessions=session_factory,
        gateway=ModelGateway(
            FakeModel(MODEL, SCRIPT), MODEL, session_factory, max_output_tokens=4000
        ),
        backend=DockerSandboxBackend(),
        checkpointer=checkpointer,
        settings=Settings(target_app_source=str(planted.repo), target_app_commit="HEAD"),
        stop=asyncio.Event(),
    )
    assert await agent_step(deps)  # Specify
    assert await agent_step(deps)  # Implement and verify
    assert await state_of(session_factory, ticket_id) is State.PREVIEW_READY

    async with session_factory() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        await enqueue(session, ticket, Stage.RE_VERIFY, "Looks right", Actor.REQUESTER)
    # Another change lands upstream after the preview was made.
    readme = planted.repo / "README.md"
    readme.write_text(readme.read_text() + "\nA change merged while the fix waited.\n")
    run_git(planted.repo, "commit", "--quiet", "-am", "Upstream: a note in the README")
    latest = run_git(planted.repo, "rev-parse", "HEAD")

    assert await agent_step(deps)  # Re-verify

    assert await state_of(session_factory, ticket_id) is State.APPROVED
    async with session_factory() as session:
        [change] = list(await session.scalars(select(ApprovedChange)))
        events = list(
            await session.scalars(select(TimelineEvent).where(TimelineEvent.kind == "re_verified"))
        )
    assert change.base_commit == latest
    assert (change.files_changed, change.lines_changed, change.large) == (1, 2, False)
    [event] = events
    assert [check["passed"] for check in event.data["checks"]] == [True, True, True, True]
    copy = await open_working_copy(ticket_id)
    assert copy.base_commit == latest
    assert CORRECT in (copy.path / ROUTE).read_text()
    assert (copy.path / TEST_PATH).exists()
    assert "A change merged" in (copy.path / "README.md").read_text()
