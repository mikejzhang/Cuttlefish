"""A worker killed mid-stage resumes from its last checkpoint (task 2.3, spec section 8).

The worker runs as a real process. It is killed with SIGKILL, so nothing gets to clean
up, part-way through Implement; a new process then finishes the ticket. At most one
step repeats, and the working copy matches the checkpoint it resumed from.
"""

import asyncio
import os
import signal
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import yaml
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy import URL, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import ModelCall, Ticket
from cuttlefish.harness.checkpoints import latest_state
from cuttlefish.harness.implement import implement_graph
from cuttlefish.harness.stage import thread_id
from cuttlefish.lifecycle.queue import enqueue
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.sandbox import open_working_copy
from tests.harness.conftest import MODEL
from tests.lifecycle.helpers import history, new_ticket

PROJECT = Path(__file__).parents[2]  # cuttlefish/, where `python -m tests...` runs
TEST_PATH = "e2e/cuttlefish/answer.spec.ts"


def tool(name: str, delay_s: float = 0, **tool_input: object) -> dict[str, object]:
    block = {"type": "tool_use", "name": name, "input": tool_input}
    return {"content": [block], "delay_s": delay_s}


SPECIFY_REPLIES = [
    tool("write_file", path=TEST_PATH, content="test('42', () => {});\n"),
    tool("finish", test_path=TEST_PATH, summary="Reproduces it"),
]
IMPLEMENT_REPLIES = [
    tool("edit_file", 0.3, path="src/app.ts", old="41", new="42"),
    tool("read_file", 0.3, path="src/app.ts"),
    tool("read_file", 0.3, path="tests/app.test.ts"),
    tool("finish", 0.3, summary="Fixed"),
]
SCRIPT = {"model": MODEL, "stages": {"specify": SPECIFY_REPLIES, "implement": IMPLEMENT_REPLIES}}


def start_worker(env: dict[str, str], log: Path) -> subprocess.Popen[bytes]:
    with log.open("ab") as output:
        return subprocess.Popen(
            [sys.executable, "-m", "tests.worker.run_worker"],
            cwd=PROJECT,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )


async def wait_for(check: Callable[[], Awaitable[bool]], timeout_s: float, log: Path) -> None:
    deadline = time.monotonic() + timeout_s
    while not await check():
        if time.monotonic() > deadline:
            output = await asyncio.to_thread(log.read_text)
            raise AssertionError(f"timed out; worker log:\n{output}")
        await asyncio.sleep(0.05)


async def calls(sessions: async_sessionmaker[AsyncSession], stage: str) -> int:
    async with sessions() as session:
        query = select(func.count()).where(ModelCall.stage == stage)
        return await session.scalar(query) or 0


async def state(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> State:
    async with sessions() as session:
        return (await session.get_one(Ticket, ticket_id)).state


async def test_a_killed_worker_resumes_from_its_last_checkpoint(
    session_factory: async_sessionmaker[AsyncSession],
    database_url: URL,
    checkpointer: AsyncPostgresSaver,  # creates and empties the checkpoint tables
    app_repo: Path,
    workspaces: Path,
    tmp_path: Path,
) -> None:
    async with session_factory() as session, session.begin():
        ticket = await new_ticket(session)
        ticket = await transition(session, ticket, State.TRIAGING, "Triage", Actor.SYSTEM)
        ticket = await enqueue(session, ticket, Stage.SPECIFY, "Actionable", Actor.SYSTEM)
    ticket_id = ticket.id
    script = tmp_path / "model.yml"
    script.write_text(yaml.safe_dump(SCRIPT))
    env = {
        **os.environ,
        "CUTTLEFISH_DATABASE_URL": database_url.render_as_string(hide_password=False),
        "CUTTLEFISH_WORKSPACES_DIR": str(workspaces),
        "CUTTLEFISH_MODEL": f"fake:{script}",
        "CUTTLEFISH_TARGET_APP_SOURCE": str(app_repo),
        "CUTTLEFISH_WORKER_POLL_SECONDS": "0.1",
        "CUTTLEFISH_MAX_OUTPUT_TOKENS": "1000",
    }
    log = tmp_path / "worker.log"

    first = start_worker(env, log)
    try:
        # Kill it part-way through Implement: after the fix and one more model call.
        async def mid_implement() -> bool:
            return await calls(session_factory, "implement") >= 2

        await wait_for(mid_implement, 60, log)
    finally:
        first.send_signal(signal.SIGKILL)
        first.wait(10)
    assert await state(session_factory, ticket_id) in (State.IMPLEMENTING, State.VERIFYING)
    calls_before = await calls(session_factory, "implement")

    second = start_worker(env, log)
    try:

        async def finished() -> bool:
            return await state(session_factory, ticket_id) is State.PREVIEW_READY

        await wait_for(finished, 60, log)
    finally:
        second.send_signal(signal.SIGTERM)
        assert second.wait(30) == 0, log.read_text()

    # At most one model step repeated, across the kill.
    implement_calls = await calls(session_factory, "implement")
    assert len(IMPLEMENT_REPLIES) <= implement_calls <= len(IMPLEMENT_REPLIES) + 1, log.read_text()
    assert calls_before <= implement_calls
    assert await calls(session_factory, "specify") == 2

    # The ticket went through each state once, with no step repeated in its history.
    async with session_factory() as session:
        assert [to for _, to in await history(session, ticket_id)] == [
            State.RECEIVED,
            State.TRIAGING,
            State.QUEUED,
            State.SPECIFYING,
            State.IMPLEMENTING,
            State.VERIFYING,
            State.PREVIEW_READY,
        ]

    # The working copy holds the fix, at the commit of the run's last checkpoint.
    copy = await open_working_copy(ticket_id)
    assert (copy.path / "src" / "app.ts").read_text() == "export const answer = 42;\n"
    final = await latest_state(implement_graph(checkpointer), thread_id(ticket_id, "implement", 1))
    assert final is not None
    assert final["commit"] == await copy.head()
    assert f"Ticket {ticket_id}: resuming implement run 1" in log.read_text()
