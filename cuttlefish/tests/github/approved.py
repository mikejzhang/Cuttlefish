"""An approved ticket for pull request tests: what re-verification would have left, built
directly on the fake GitHub's repository."""

import subprocess
import uuid
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import AcceptanceTest, ApprovedChange, ModelCall, Ticket
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.sandbox import FrozenTest
from tests.github.fakes import run_git, write_files
from tests.lifecycle.helpers import TO_PREVIEW_READY, new_ticket, walk

TEST = FrozenTest.of("e2e/cuttlefish/answer.spec.ts", "test('answer is 42', () => {});\n")
SUMMARY = "The answer was off by one. It is now 42."
TITLE = "The answer is wrong"


@dataclass(frozen=True)
class Approved:
    ticket_id: int
    base: str
    change: ApprovedChange


async def approved_ticket(
    sessions: async_sessionmaker[AsyncSession],
    remote: Path,
    scratch: Path,
    *,
    files: dict[str, str] | None = None,
    large: bool = False,
    cost: Decimal = Decimal("1.2345"),
) -> Approved:
    """A ticket in *Approved*, its change made on the remote's main (but not pushed)."""
    base, diff = make_change(remote, scratch, files or CHANGE)
    async with sessions() as session, session.begin():
        ticket = await new_ticket(session, TITLE)
        ticket = await walk(session, ticket, TO_PREVIEW_READY)
        ticket = await transition(
            session, ticket, State.QUEUED, "Approved", Actor.REQUESTER, queued_for=Stage.RE_VERIFY
        )
        ticket = await transition(session, ticket, State.RE_VERIFYING, "Claimed", Actor.SYSTEM)
        session.add(
            AcceptanceTest(
                ticket_id=ticket.id, version=1, path=TEST.path, content=TEST.content,
                sha256=TEST.sha256, base_commit=base, failed_on_original=True, frozen=True,
            )
        )  # fmt: skip
        session.add(
            ModelCall(
                ticket_id=ticket.id, stage="implement", model="test", input_tokens=1,
                output_tokens=1, cost_usd=cost, duration_ms=1,
            )
        )  # fmt: skip
        change = ApprovedChange(
            ticket_id=ticket.id, base_commit=base, diff=diff, files_changed=1, lines_changed=2,
            large=large, summary=SUMMARY,
        )  # fmt: skip
        session.add(change)
        await transition(session, ticket, State.APPROVED, "Re-verified", Actor.SYSTEM)
    return Approved(ticket.id, base, change)


CHANGE = {"src/app.ts": "export const answer = 42;\n"}


def make_change(remote: Path, scratch: Path, files: dict[str, str]) -> tuple[str, bytes]:
    """The remote's head, and a change to `files` on it with the acceptance test, as a
    binary diff."""
    clone = scratch / f"change-{uuid.uuid4().hex[:8]}"
    scratch.mkdir(parents=True, exist_ok=True)
    run_git(scratch, "clone", "--quiet", str(remote), str(clone))
    base = run_git(clone, "rev-parse", "HEAD")
    write_files(clone, {**files, TEST.path: TEST.content})
    run_git(clone, "add", "--all")
    run_git(clone, "commit", "--quiet", "-m", "The change")
    return base, run_git_bytes(clone, "diff", "--binary", base, "HEAD")


def run_git_bytes(repo: Path, *args: str) -> bytes:
    return subprocess.run(  # noqa: S603  (fixed git commands in tests)
        ["git", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
    ).stdout


async def ticket_state(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> State:
    async with sessions() as session:
        return (await session.get_one(Ticket, ticket_id)).state
