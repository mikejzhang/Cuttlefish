"""Fixtures for the Approval package's tests (PLAN.md milestone 4): the API client and
sign-in from `tests/api`, the worker's dependencies and fake sandbox from
`tests/worker`, and helpers to put a ticket where a person decides on its change."""

import json
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import (
    AcceptanceTest,
    ApprovalMode,
    OwnerSettings,
    Rejection,
    RejectionStatus,
    Ticket,
    TimelineEvent,
    User,
    UserRole,
)
from cuttlefish.gateway.fake import FakeReply, FakeUsage
from cuttlefish.lifecycle.states import Actor, State

# Fixtures shared with the API and worker tests, re-exported so pytest finds them here.
from tests.api.conftest import client as client
from tests.api.conftest import clock as clock
from tests.api.conftest import owner as owner
from tests.api.conftest import redactor as redactor
from tests.api.conftest import requester as requester
from tests.api.conftest import settings as settings
from tests.api.conftest import sign_in
from tests.lifecycle.helpers import SYS, TO_PREVIEW_READY, Step, new_ticket, walk
from tests.worker.conftest import app_repo as app_repo
from tests.worker.conftest import backend as backend
from tests.worker.conftest import checkpointer as checkpointer
from tests.worker.conftest import make_deps as make_deps
from tests.worker.conftest import spans as spans
from tests.worker.conftest import workspaces as workspaces

type Sessions = async_sessionmaker[AsyncSession]

TO_EXPIRED: list[Step] = [*TO_PREVIEW_READY, (State.EXPIRED_NO_RESPONSE, SYS)]
TEST_PATH = "e2e/cuttlefish/due-date.spec.ts"
TEST_CONTENT = "test('the due date is kept after saving', async () => { /* ... */ });\n"


def classified(route: str, reason: str = "The comment says the date is still lost.") -> FakeReply:
    """The classifier's structured answer, as the fake model returns it."""
    text = json.dumps({"route": route, "reason": reason})
    return FakeReply(content=({"type": "text", "text": text},), usage=FakeUsage(output_tokens=20))


async def sign_in_as(client: AsyncClient, sub: str) -> int:
    """Sign `client` in as `sub`, returning the user's id."""
    assert (await sign_in(client, sub=sub, name=sub.title())).status_code == 303
    return (await client.get("/api/me")).json()["id"]


async def ticket_in(
    sessions: Sessions,
    steps: list[Step] = TO_PREVIEW_READY,
    *,
    requester_id: int | None = None,
    frozen: bool = True,
) -> int:
    """A ticket moved along `steps` through the lifecycle, with a frozen test."""
    async with sessions() as session, session.begin():
        ticket = await new_ticket(session)
        ticket.requester_id = requester_id
        ticket = await walk(session, ticket, steps)
        if frozen:
            session.add(
                AcceptanceTest(
                    ticket_id=ticket.id,
                    version=1,
                    path=TEST_PATH,
                    content=TEST_CONTENT,
                    sha256="0" * 64,
                    base_commit="abc123",
                    failed_on_original=True,
                    frozen=True,
                )
            )
        return ticket.id


async def a_user(sessions: Sessions, external_id: str, role: UserRole = UserRole.REQUESTER) -> int:
    async with sessions() as session, session.begin():
        user = User(external_id=external_id, name=external_id, email="", role=role)
        session.add(user)
        await session.flush()
        return user.id


async def rejection_on(
    sessions: Sessions,
    ticket_id: int,
    comment: str,
    *,
    author_id: int,
    actor: Actor = Actor.REQUESTER,
    status: RejectionStatus = RejectionStatus.WAITING,
) -> int:
    """A rejection recorded as the API records it."""
    async with sessions() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        rejection = Rejection(
            ticket_id=ticket_id,
            author_id=author_id,
            actor=actor,
            from_state=ticket.state,
            comment=comment,
            status=status,
        )
        session.add(rejection)
        await session.flush()
        return rejection.id


async def set_owner(sessions: Sessions, **values: object) -> None:
    async with sessions() as session, session.begin():
        await session.execute(update(OwnerSettings).values(**values))


async def set_mode(sessions: Sessions, mode: ApprovalMode) -> None:
    await set_owner(sessions, approval_mode=mode)


async def set_spend_limit(sessions: Sessions, ticket_id: int, usd: str) -> None:
    async with sessions() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        ticket.spend_limit_usd = Decimal(usd)


async def load(sessions: Sessions, ticket_id: int) -> Ticket:
    async with sessions() as session:
        return await session.get_one(Ticket, ticket_id)


async def load_rejection(sessions: Sessions, rejection_id: int) -> Rejection:
    async with sessions() as session:
        return await session.get_one(Rejection, rejection_id)


async def events(sessions: Sessions, ticket_id: int, kind: str) -> list[TimelineEvent]:
    async with sessions() as session:
        query = select(TimelineEvent).where(
            TimelineEvent.ticket_id == ticket_id, TimelineEvent.kind == kind
        )
        return list(await session.scalars(query.order_by(TimelineEvent.id)))
