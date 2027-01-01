"""Following a ticket's pull request until the owner merges or closes it (7.7, ADR-0010).

Two ways in, one way to apply:

- GitHub's `pull_request` webhook, when it is closed (`api/routes/github.py`);
- a periodic check of every open pull request, which catches a missed webhook
  (`check_open_pull_requests`, run by the API's background task).

Both call `apply_closed()`, which locks the pull request's row and does nothing if it
is no longer open, so a repeated or late delivery changes nothing. Merged: the ticket
becomes *Merged*. Closed without merging: *Not merged*, with the owner's last comment
on the pull request as the reason if there is one. GitHub reports these, so the move is
made by the system (spec section 8).

Tracking carries on while the pipeline is paused (7.9).
"""

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import PullRequest, PullRequestStatus, Ticket
from cuttlefish.github.app import GitHubApp
from cuttlefish.lifecycle.states import Actor, State
from cuttlefish.lifecycle.transitions import transition

__all__ = ["MERGED_REASON", "apply_closed", "check_open_pull_requests", "not_merged_reason"]

logger = logging.getLogger(__name__)

MERGED_REASON = "The developer merged the fix."
REASON_CHARS = 2_000


def not_merged_reason(comment: str | None) -> str:
    if comment:
        return f"The developer closed the pull request without merging it: {comment}"
    return "The developer closed the pull request without merging it."


async def apply_closed(
    sessions: async_sessionmaker[AsyncSession],
    app: GitHubApp,
    number: int,
    *,
    merged: bool,
    closed_by: str | None,
) -> bool:
    """Apply a closed pull request to its ticket. Returns True if this call changed
    anything; False for a pull request Cuttlefish doesn't know or has already closed."""
    async with sessions() as session:
        row = await session.scalar(select(PullRequest).where(PullRequest.number == number))
        if row is None or row.status is not PullRequestStatus.OPEN:
            return False
    # Read the owner's comment before locking anything: it is a call to GitHub.
    comment = None if merged else await _last_comment(app, number, closed_by)

    async with sessions() as session, session.begin():
        row = await session.scalar(
            select(PullRequest).where(PullRequest.number == number).with_for_update()
        )
        if row is None or row.status is not PullRequestStatus.OPEN:
            return False  # a repeated delivery got here first
        row.status = PullRequestStatus.MERGED if merged else PullRequestStatus.CLOSED
        row.closed_reason = comment
        row.updated_at = func.now()  # pyright: ignore[reportAttributeAccessIssue]
        ticket = await session.get_one(Ticket, row.ticket_id)
        if ticket.state is State.APPROVED:
            to_state = State.MERGED if merged else State.NOT_MERGED
            reason = MERGED_REASON if merged else not_merged_reason(comment)
            await transition(session, ticket, to_state, reason, Actor.SYSTEM)
        else:
            logger.warning(
                "Pull request #%s closed, but ticket %s is %s", number, ticket.id, ticket.state
            )
    logger.info("Pull request #%s %s", number, "merged" if merged else "closed")
    return True


async def check_open_pull_requests(
    sessions: async_sessionmaker[AsyncSession], app: GitHubApp
) -> int:
    """Ask GitHub about every open pull request and apply the closed ones. Returns how
    many it applied."""
    async with sessions() as session:
        numbers = list(
            await session.scalars(
                select(PullRequest.number).where(PullRequest.status == PullRequestStatus.OPEN)
            )
        )
    applied = 0
    for number in numbers:
        if number is None:
            continue
        pull = await app.json("GET", f"/repos/{app.repository}/pulls/{number}")
        if pull.get("state") != "closed":
            continue
        merged = bool(pull.get("merged"))
        closed_by = None
        if not merged:  # the pull request doesn't say who closed it; its issue does
            issue = await app.json("GET", f"/repos/{app.repository}/issues/{number}")
            closed_by = _login(issue.get("closed_by"))
        if await apply_closed(sessions, app, number, merged=merged, closed_by=closed_by):
            applied += 1
    return applied


async def _last_comment(app: GitHubApp, number: int, closed_by: str | None) -> str | None:
    """The last comment on the pull request by whoever closed it, or, if that isn't
    known, by anyone but a bot. Only the owner acts on these pull requests (7.7)."""
    comments: list[dict[str, Any]] = await app.json(
        "GET",
        f"/repos/{app.repository}/issues/{number}/comments",
        params={"per_page": 100},
    )
    for comment in reversed(comments):
        user: dict[str, Any] = comment.get("user") or {}
        if closed_by is not None and _login(user) != closed_by:
            continue
        if closed_by is None and user.get("type") == "Bot":
            continue
        text = " ".join(str(comment.get("body") or "").split())
        if text:
            return text[:REASON_CHARS]
    return None


def _login(user: Any) -> str | None:
    if isinstance(user, dict):
        login = user.get("login")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        return login if isinstance(login, str) else None
    return None
