"""End to end (task 2.4): a scripted fake model fixes a planted bug in the real stand-in.

Everything is real except the model: the worker's agent loop, the gateway (budget
check and spend), both stage graphs with the Postgres checkpointer, and Docker
sandboxes with no network running the stand-in's own commands. The fake model only
decides what to write; whether it worked is decided by the deterministic checks:

1. Specify: the acceptance test must fail on the planted commit (it gets "okay").
2. Implement: the fix, then all four checks of spec 7.5 and the protected-path diff.

Needs Docker and the pinned stand-in, like the sandbox tests (`pytest -m docker`).
"""

import asyncio

import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings
from cuttlefish.db.models import AcceptanceTest, ModelCall, Ticket, TimelineEvent
from cuttlefish.gateway import ModelGateway
from cuttlefish.gateway.fake import FakeModel, FakeReply, FakeUsage
from cuttlefish.harness.checkpoints import latest_state
from cuttlefish.harness.implement import implement_graph
from cuttlefish.harness.sandbox import DockerSandboxBackend
from cuttlefish.harness.stage import thread_id
from cuttlefish.lifecycle.queue import enqueue
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.sandbox import (
    FAILS_ON_ORIGINAL,
    FULL_SUITE,
    LINT_AND_TYPECHECK,
    PASSES_WITH_CHANGE,
    open_working_copy,
)
from cuttlefish.sandbox.verify import sha256_text
from cuttlefish.worker.agent import WorkerDeps, agent_step
from tests.e2e.conftest import BUGGY, CORRECT, ROUTE, Planted
from tests.lifecycle.helpers import history, new_ticket

pytestmark = pytest.mark.docker

MODEL = "claude-opus-5-5"
TEST_PATH = "e2e/cuttlefish/health-says-ok.spec.ts"
ACCEPTANCE_TEST = """import { expect, test } from "@playwright/test";

test("the health check reports ok", async ({ request }) => {
  const response = await request.get("/api/health");
  expect(await response.json()).toEqual({ status: "ok" });
});
"""
REPORT = {
    "title": "Health check says okay",
    "steps_to_reproduce": "1. Open /api/health",
    "expected_result": 'It answers {"status": "ok"}',
    "actual_result": 'It answers {"status": "okay"}',
    "page_url": "/api/health",
}


def reply(name: str, **tool_input: object) -> FakeReply:
    block = {"type": "tool_use", "name": name, "input": tool_input}
    return FakeReply(content=(block,), usage=FakeUsage(input_tokens=2000, output_tokens=200))


SCRIPT = {
    "specify": [
        reply("read_file", path=ROUTE),
        reply("write_file", path=TEST_PATH, content=ACCEPTANCE_TEST),
        reply("finish", test_path=TEST_PATH, summary="Checks the health check's body"),
    ],
    "implement": [
        reply("edit_file", path=ROUTE, old=BUGGY, new=CORRECT),
        reply("finish", summary="The health check answers ok again"),
    ],
}


async def test_a_fake_model_fixes_a_planted_bug_in_the_real_sandbox(
    session_factory: async_sessionmaker[AsyncSession],
    checkpointer: AsyncPostgresSaver,
    planted: Planted,
) -> None:
    async with session_factory() as session, session.begin():
        ticket = await new_ticket(session)
        ticket = await transition(session, ticket, State.TRIAGING, "Triage", Actor.SYSTEM)
        ticket = await enqueue(session, ticket, Stage.SPECIFY, "Actionable", Actor.SYSTEM)
    ticket_id = ticket.id
    async with session_factory() as session, session.begin():
        stored = await session.get_one(Ticket, ticket_id)
        stored.intake = REPORT

    fake = FakeModel(MODEL, SCRIPT)
    deps = WorkerDeps(
        sessions=session_factory,
        gateway=ModelGateway(fake, MODEL, session_factory, max_output_tokens=4000),
        backend=DockerSandboxBackend(),
        checkpointer=checkpointer,
        settings=Settings(target_app_source=str(planted.repo), target_app_commit=planted.base),
        stop=asyncio.Event(),
    )

    # Specify, then Implement and verify: two rounds of the agent loop.
    assert await agent_step(deps)
    async with session_factory() as session:
        assert (await session.get_one(Ticket, ticket_id)).state is State.IMPLEMENTING
    assert await agent_step(deps)

    async with session_factory() as session:
        final = await session.get_one(Ticket, ticket_id)
        assert final.state is State.PREVIEW_READY, final.state
        assert final.base_commit == planted.base
        assert final.attempts == 0
        assert [to for _, to in await history(session, ticket_id)] == [
            State.RECEIVED,
            State.TRIAGING,
            State.QUEUED,
            State.SPECIFYING,
            State.IMPLEMENTING,
            State.VERIFYING,
            State.PREVIEW_READY,
        ]

        # The acceptance test failed on the original and was frozen as written.
        [frozen] = list(await session.scalars(select(AcceptanceTest)))
        assert (frozen.path, frozen.frozen, frozen.failed_on_original) == (TEST_PATH, True, True)
        assert frozen.content == ACCEPTANCE_TEST
        assert frozen.sha256 == sha256_text(ACCEPTANCE_TEST)
        assert frozen.base_commit == planted.base

        # Every model call went through the gateway and was paid for.
        calls = await session.scalar(select(func.count()).select_from(ModelCall))
        assert calls == len(SCRIPT["specify"]) + len(SCRIPT["implement"])
        steps = list(
            await session.scalars(
                select(TimelineEvent.kind).where(TimelineEvent.kind != "state_changed")
            )
        )
        assert "acceptance_test_run" in steps
        assert "verify_started" in steps

    # All four checks passed, and no protected path changed.
    state = await latest_state(implement_graph(checkpointer), thread_id(ticket_id, "implement", 1))
    assert state is not None
    verified = state.get("last_verify")
    assert verified is not None
    assert verified["passed"] is True
    assert [(check["name"], check["passed"]) for check in verified["checks"]] == [
        (FAILS_ON_ORIGINAL, True),
        (PASSES_WITH_CHANGE, True),
        (FULL_SUITE, True),
        (LINT_AND_TYPECHECK, True),
    ]
    assert verified["protected_paths_changed"] == []

    # The fix is in the working copy, at the commit the last checkpoint recorded.
    copy = await open_working_copy(ticket_id)
    assert CORRECT in (copy.path / ROUTE).read_text()
    assert state["commit"] == await copy.head()
