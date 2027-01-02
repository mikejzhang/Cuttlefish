"""Re-verifying an approved change on the latest code (spec 7.7, interface J), with the
fake sandbox: the working copy and git are real, and verify is scripted.

Each test sets up what Specify and Implement would have left: a ticket in
*Re-verifying* with a frozen acceptance test, and a working copy holding the test and
the fix. The target app's repository (`app_repo`, the source) then gets a new upstream
commit, as if another change had merged since the preview.
"""

from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from cuttlefish.db.models import AcceptanceTest, ApprovedChange, Ticket, TimelineEvent, Visibility
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.sandbox import (
    FAILS_ON_ORIGINAL,
    FULL_SUITE,
    FrozenTest,
    VerifyResult,
    WorkingCopy,
    create_working_copy,
    open_working_copy,
)
from cuttlefish.worker.agent import NEEDS_OWNER_REASON, agent_step
from cuttlefish.worker.faults import FaultWatch
from cuttlefish.worker.reverify import APPROVED_REASON, run_reverify
from tests.harness.conftest import run_git
from tests.harness.fakes import FakeBackend, verify_result
from tests.lifecycle.helpers import new_ticket

# Fixtures shared with the worker tests, re-exported so pytest finds them here.
from tests.worker.conftest import MakeDeps
from tests.worker.conftest import app_repo as app_repo
from tests.worker.conftest import backend as backend
from tests.worker.conftest import checkpointer as checkpointer
from tests.worker.conftest import make_deps as make_deps
from tests.worker.conftest import workspaces as workspaces

S = State
TEST = FrozenTest.of("e2e/cuttlefish/answer.spec.ts", "test('answer is 42', () => {});\n")
SUMMARY = "The answer was off by one; it is now 42."


async def approved_ticket(
    sessions: async_sessionmaker[AsyncSession], app_repo: Path
) -> tuple[int, WorkingCopy]:
    """A ticket in *Re-verifying*, with a frozen test and a verified fix in its working
    copy, made on the app's first commit."""
    async with sessions() as session, session.begin():
        ticket = await new_ticket(session)
    copy = await create_working_copy(ticket.id, str(app_repo), "main")
    (copy.path / TEST.path).parent.mkdir(parents=True)
    (copy.path / TEST.path).write_text(TEST.content)
    await copy.commit("The acceptance test")
    (copy.path / "src" / "app.ts").write_text("export const answer = 42;\n")
    await copy.commit("The fix")
    async with sessions() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket.id)
        ticket.base_commit = copy.base_commit
        session.add(
            AcceptanceTest(
                ticket_id=ticket.id, version=1, path=TEST.path, content=TEST.content,
                sha256=TEST.sha256, base_commit=copy.base_commit, failed_on_original=True,
                frozen=True,
            )
        )  # fmt: skip
        for to_state, reason in (
            (S.TRIAGING, "Triage"),
            (S.SPECIFYING, "Specify"),
            (S.IMPLEMENTING, "Test written"),
            (S.VERIFYING, "Verifying"),
            (S.PREVIEW_READY, SUMMARY),
        ):
            if to_state is S.SPECIFYING:
                ticket = await transition(
                    session, ticket, S.QUEUED, "Actionable", Actor.SYSTEM, queued_for=Stage.SPECIFY
                )
            ticket = await transition(session, ticket, to_state, reason, Actor.SYSTEM)
        ticket = await transition(
            session, ticket, S.QUEUED, "Approved", Actor.REQUESTER, queued_for=Stage.RE_VERIFY
        )
    return ticket.id, copy


def upstream_commit(app_repo: Path, files: dict[str, str]) -> str:
    for name, content in files.items():
        (app_repo / name).parent.mkdir(parents=True, exist_ok=True)
        (app_repo / name).write_text(content)
    run_git(app_repo, "add", "--all")
    run_git(app_repo, "commit", "--quiet", "-m", "Upstream change")
    return run_git(app_repo, "rev-parse", "HEAD")


async def get(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> Ticket:
    async with sessions() as session:
        return await session.get_one(Ticket, ticket_id)


async def approved_changes(sessions: async_sessionmaker[AsyncSession]) -> list[ApprovedChange]:
    async with sessions() as session:
        rows = await session.scalars(select(ApprovedChange).options(undefer(ApprovedChange.diff)))
        return list(rows)


async def events(sessions: async_sessionmaker[AsyncSession], kind: str) -> list[TimelineEvent]:
    async with sessions() as session:
        query = select(TimelineEvent).where(TimelineEvent.kind == kind).order_by(TimelineEvent.id)
        return list(await session.scalars(query))


async def latest_reason(sessions: async_sessionmaker[AsyncSession]) -> str:
    return (await events(sessions, "state_changed"))[-1].message


async def test_a_clean_rebase_passes_and_the_ticket_is_approved(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    app_repo: Path,
    backend: FakeBackend,
) -> None:
    ticket_id, _ = await approved_ticket(session_factory, app_repo)
    latest = upstream_commit(app_repo, {"src/other.ts": "export const other = 1;\n"})
    deps, _ = make_deps({})

    assert await agent_step(deps)  # claims the queued ticket and re-verifies it

    ticket = await get(session_factory, ticket_id)
    assert ticket.state is S.APPROVED
    assert ticket.base_commit == latest
    [change] = await approved_changes(session_factory)
    assert change.base_commit == latest
    assert (change.files_changed, change.lines_changed, change.large) == (1, 2, False)
    assert change.summary == SUMMARY
    assert b"answer = 42" in change.diff
    assert TEST.path.encode() in change.diff  # the acceptance test goes with the change
    assert await latest_reason(session_factory) == f"Approved: {APPROVED_REASON}"
    # The working copy holds the latest code with the change on top, as one commit.
    copy = await open_working_copy(ticket_id)
    assert copy.base_commit == latest
    assert run_git(copy.path, "rev-parse", "HEAD~1") == latest
    assert (copy.path / "src" / "other.ts").exists()
    assert (copy.path / "src" / "app.ts").read_text() == "export const answer = 42;\n"
    assert backend.calls.verified == [TEST]
    [event] = await events(session_factory, "re_verified")
    assert event.visibility is Visibility.OWNER


async def test_a_conflict_sends_the_ticket_back_to_implementing_on_the_latest_code(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], app_repo: Path,
    backend: FakeBackend,
) -> None:  # fmt: skip
    ticket_id, _ = await approved_ticket(session_factory, app_repo)
    latest = upstream_commit(app_repo, {"src/app.ts": "export const answer = 40;\n"})
    deps, _ = make_deps({})

    assert await agent_step(deps)

    ticket = await get(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for) == (S.QUEUED, Stage.IMPLEMENT)
    assert ticket.base_commit == latest
    reason = await latest_reason(session_factory)
    assert "conflicts" in reason
    assert "src/app.ts" in reason
    assert backend.calls.verified == []  # nothing to check
    assert await approved_changes(session_factory) == []
    # Implement starts again from the latest code and the frozen test only.
    copy = await open_working_copy(ticket_id)
    assert copy.base_commit == latest
    assert run_git(copy.path, "rev-parse", "HEAD~1") == latest
    assert (copy.path / "src" / "app.ts").read_text() == "export const answer = 40;\n"
    assert (copy.path / TEST.path).read_text() == TEST.content
    assert run_git(copy.path, "status", "--porcelain") == ""
    [event] = await events(session_factory, "re_verify_failed")
    assert event.data["conflicts"] == ["src/app.ts"]
    # The earlier change is kept, for the owner.
    assert "answer = 42" in run_git(
        copy.path, "show", f"{event.data['previous_change']}:src/app.ts"
    )


async def test_a_failed_check_sends_it_back_keeping_the_rebased_change(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], app_repo: Path,
    backend: FakeBackend,
) -> None:  # fmt: skip
    ticket_id, _ = await approved_ticket(session_factory, app_repo)
    latest = upstream_commit(app_repo, {"src/other.ts": "export const other = 1;\n"})
    backend.script.verify_results.append(verify_result(failing=[FULL_SUITE]))
    deps, _ = make_deps({})

    assert await agent_step(deps)

    ticket = await get(session_factory, ticket_id)
    assert (ticket.state, ticket.queued_for) == (S.QUEUED, Stage.IMPLEMENT)
    assert "failed: the full test suite" in await latest_reason(session_factory)
    copy = await open_working_copy(ticket_id)
    assert run_git(copy.path, "rev-parse", "HEAD~1") == latest
    assert (copy.path / "src" / "app.ts").read_text() == "export const answer = 42;\n"
    assert await approved_changes(session_factory) == []


async def test_a_test_that_passes_on_the_latest_code_needs_the_owner(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], app_repo: Path,
    backend: FakeBackend,
) -> None:  # fmt: skip
    ticket_id, _ = await approved_ticket(session_factory, app_repo)
    upstream_commit(app_repo, {"src/other.ts": "export const other = 1;\n"})
    backend.script.verify_results.append(verify_result(failing=[FAILS_ON_ORIGINAL]))
    deps, _ = make_deps({})

    assert await agent_step(deps)

    assert (await get(session_factory, ticket_id)).state is S.NEEDS_OWNER
    assert await latest_reason(session_factory) == f"Needs owner: {NEEDS_OWNER_REASON}"
    [event] = await events(session_factory, "needs_owner")
    assert event.visibility is Visibility.OWNER
    assert "no longer fails on the latest code" in event.message


class CrashingBackend(FakeBackend):
    """Raises from the first `verify`, as if the worker died mid-check."""

    def __init__(self) -> None:
        super().__init__()
        self.crashes = 1

    async def verify(self, copy: WorkingCopy, test: FrozenTest) -> VerifyResult:
        if self.crashes:
            self.crashes -= 1
            raise RuntimeError("the worker died")
        return await super().verify(copy, test)


async def test_a_run_interrupted_after_the_rebase_starts_again_from_the_saved_change(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], app_repo: Path
) -> None:
    ticket_id, _ = await approved_ticket(session_factory, app_repo)
    latest = upstream_commit(app_repo, {"src/other.ts": "export const other = 1;\n"})
    deps, _ = make_deps({})
    deps = replace(deps, backend=CrashingBackend())

    with pytest.raises(RuntimeError, match="the worker died"):
        await agent_step(deps)
    assert (await get(session_factory, ticket_id)).state is S.RE_VERIFYING
    assert await agent_step(deps)  # resumed: the ticket is still in Re-verifying

    assert (await get(session_factory, ticket_id)).state is S.APPROVED
    [change] = await approved_changes(session_factory)
    assert (change.base_commit, change.files_changed, change.lines_changed) == (latest, 1, 2)
    copy = await open_working_copy(ticket_id)
    assert run_git(copy.path, "rev-parse", "HEAD~1") == latest  # applied once, not twice
    # Once approved, running it again does nothing.
    await run_reverify(deps, ticket_id)
    assert len(await approved_changes(session_factory)) == 1


async def test_a_paused_pipeline_waits_and_then_re_verifies(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], app_repo: Path,
    backend: FakeBackend,
) -> None:  # fmt: skip
    ticket_id, _ = await approved_ticket(session_factory, app_repo)
    async with session_factory() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        await transition(session, ticket, S.RE_VERIFYING, "Claimed", Actor.SYSTEM)
    await set_paused(session_factory, paused=True)
    deps, _ = make_deps({})

    assert not await agent_step(deps)  # paused: nothing happens
    await run_reverify(deps, ticket_id)  # and a run already going stops before checking
    assert backend.calls.verified == []
    assert (await get(session_factory, ticket_id)).state is S.RE_VERIFYING

    await set_paused(session_factory, paused=False)
    assert await agent_step(deps)
    assert (await get(session_factory, ticket_id)).state is S.APPROVED


class CancellingBackend(FakeBackend):
    """The owner cancels the ticket while its checks run."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        super().__init__()
        self.sessions = sessions

    async def verify(self, copy: WorkingCopy, test: FrozenTest) -> VerifyResult:
        async with self.sessions() as session, session.begin():
            ticket = await session.get_one(Ticket, 1)
            await transition(session, ticket, S.CANCELLED, "Not needed", Actor.OWNER)
        return await super().verify(copy, test)


async def test_a_ticket_cancelled_during_its_checks_is_not_approved(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], app_repo: Path
) -> None:
    ticket_id, _ = await approved_ticket(session_factory, app_repo)
    deps, _ = make_deps({})
    deps = replace(deps, backend=CancellingBackend(session_factory))

    assert await agent_step(deps)

    assert (await get(session_factory, ticket_id)).state is S.CANCELLED
    assert await approved_changes(session_factory) == []


async def test_a_re_verify_that_keeps_failing_becomes_a_system_fault(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], app_repo: Path,
    backend: FakeBackend,
) -> None:  # fmt: skip
    ticket_id, _ = await approved_ticket(session_factory, app_repo)
    deps, _ = make_deps({})
    deps = replace(deps, backend=AlwaysCrashing())
    now = [0.0]
    watch = FaultWatch(lambda: now[0])

    for minute in (0, 5, 11):
        now[0] = minute * 60
        with pytest.raises(RuntimeError) as raised:
            await agent_step(deps)
        failed = await watch.after_error(deps, raised.value)

    assert failed
    ticket = await get(session_factory, ticket_id)
    assert (ticket.state, ticket.system_fault) == (S.FAILED, True)
    [event] = await events(session_factory, "stage_failed")
    assert event.data["stage"] == "re_verify"


class AlwaysCrashing(FakeBackend):
    async def verify(self, copy: WorkingCopy, test: FrozenTest) -> VerifyResult:
        raise RuntimeError("Docker is down")


async def set_paused(sessions: async_sessionmaker[AsyncSession], *, paused: bool) -> None:
    async with sessions() as session, session.begin():
        (await load_owner_settings(session)).paused = paused
