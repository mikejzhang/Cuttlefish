"""Opening the pull request for an approved ticket (spec 7.7, task 4.9).

For each ticket in *Approved*, the API opens one pull request on the target app's
repository: a branch `cuttlefish/ticket-<id>` from the commit the change was
re-verified on, with the change as one commit, and a body with the plain-language
summary, the acceptance test, a link to the ticket and its timeline, the total cost and,
if the change is large, a warning at the top.

**Never two, even after a crash.** Every step can be repeated:

1. The `pull_requests` row is written first, as *opening*; its ticket is unique, so a
   second attempt finds it rather than starting over.
2. The commit is built in the mirror with git's plumbing, with fixed author, committer
   and dates (the approval's time), so building it again gives the same commit ID.
3. Pushing the branch again pushes the same commit.
4. Before creating the pull request, the API asks GitHub for one from that branch, and
   adopts it if a crash came after creating it.
5. The number and address are saved and the *opening* row becomes *open*, with a
   timeline event the ticket page shows.

Approvals made during a pause get their pull request once the pipeline is unpaused
(7.9); the background task checks the pause flag before each round.
"""

import logging
import re
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from cuttlefish.config import Settings
from cuttlefish.db.models import (
    AcceptanceTest,
    ApprovedChange,
    ModelCall,
    OwnerSettings,
    PullRequest,
    PullRequestStatus,
    Ticket,
    Visibility,
)
from cuttlefish.github.app import GitHubApp, GitHubError
from cuttlefish.github.git import git_with_token
from cuttlefish.github.mirror import mirror_lock, refresh_mirror
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import State
from cuttlefish.previews.routing import portal_url
from cuttlefish.sandbox.git import GitError
from cuttlefish.tracing import record_step

__all__ = ["branch_name", "open_pull_request", "pull_request_body", "tickets_to_open"]

logger = logging.getLogger(__name__)

AUTHOR = ("Cuttlefish", "cuttlefish@users.noreply.github.com")
TITLE_CHARS = 100


def branch_name(ticket_id: int) -> str:
    return f"cuttlefish/ticket-{ticket_id}"


async def tickets_to_open(sessions: async_sessionmaker[AsyncSession]) -> list[int]:
    """Approved tickets without an open pull request: none yet, or one left *opening*."""
    opened = exists().where(
        PullRequest.ticket_id == Ticket.id, PullRequest.status != PullRequestStatus.OPENING
    )
    async with sessions() as session:
        rows = await session.scalars(
            select(Ticket.id).where(Ticket.state == State.APPROVED, ~opened).order_by(Ticket.id)
        )
        return list(rows)


async def open_pull_request(
    sessions: async_sessionmaker[AsyncSession], app: GitHubApp, ticket_id: int
) -> PullRequest | None:
    """Open the ticket's pull request, or finish opening it. Returns its row, or None
    if the ticket isn't *Approved* or already has an open pull request."""
    row = await _claim(sessions, ticket_id)
    if row is None or row.status is not PullRequestStatus.OPENING:
        return None
    settings = app.settings
    async with sessions() as session:
        ticket = await session.get_one(Ticket, ticket_id)
        change = await session.scalar(
            select(ApprovedChange)
            .where(ApprovedChange.id == row.approved_change_id)
            .options(undefer(ApprovedChange.diff))
        )
        test = await session.scalar(
            select(AcceptanceTest).where(
                AcceptanceTest.ticket_id == ticket_id, AcceptanceTest.frozen
            )
        )
        owner = await load_owner_settings(session)
        cost = await session.scalar(
            select(func.coalesce(func.sum(ModelCall.cost_usd), 0)).where(
                ModelCall.ticket_id == ticket_id
            )
        )
    if change is None or test is None:
        raise RuntimeError(f"Ticket {ticket_id} is approved without its change or test")

    commit = await _push(app, settings, ticket, change, row.branch)
    title = _title(ticket)
    body = pull_request_body(
        ticket_id, change, test, Decimal(cost or 0), owner, portal_url(settings)
    )
    pull = await _find_or_create(app, row.branch, title, body)

    async with sessions() as session, session.begin():
        row = await session.get_one(PullRequest, row.id, with_for_update=True)
        if row.status is not PullRequestStatus.OPENING:
            return row  # finished meanwhile by another round
        row.head_commit = commit
        row.number = int(pull["number"])
        row.url = str(pull["html_url"])
        row.status = PullRequestStatus.OPEN
        row.updated_at = func.now()  # pyright: ignore[reportAttributeAccessIssue]
        message = f"Pull request #{row.number} opened for the developer to review and merge"
        data: dict[str, Any] = {"number": row.number, "url": row.url, "large": row.large}
        with record_step(
            session, ticket_id, "pull_request_opened", message, Visibility.REQUESTER, data
        ):
            pass
    logger.info("Ticket %s: pull request #%s opened", ticket_id, pull["number"])
    return row


async def _claim(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> PullRequest | None:
    """The ticket's pull request row, written as *opening* if it has none. None if the
    ticket isn't *Approved*."""
    async with sessions() as session:
        existing = await _row(session, ticket_id)
        if existing is not None:
            return existing
        ticket = await session.get_one(Ticket, ticket_id)
        if ticket.state is not State.APPROVED:
            return None
        change = await session.scalar(
            select(ApprovedChange)
            .where(ApprovedChange.ticket_id == ticket_id)
            .order_by(ApprovedChange.id.desc())
            .limit(1)
        )
        if change is None:
            raise RuntimeError(f"Ticket {ticket_id} is approved without an approved change")
        row = PullRequest(
            ticket_id=ticket_id,
            approved_change_id=change.id,
            branch=branch_name(ticket_id),
            status=PullRequestStatus.OPENING,
            large=change.large,
        )
        session.add(row)
        try:
            await session.commit()
        except IntegrityError:  # another round wrote it first
            await session.rollback()
            return await _row(session, ticket_id)
        return row


async def _row(session: AsyncSession, ticket_id: int) -> PullRequest | None:
    return await session.scalar(select(PullRequest).where(PullRequest.ticket_id == ticket_id))


async def _push(
    app: GitHubApp, settings: Settings, ticket: Ticket, change: ApprovedChange, branch: str
) -> str:
    """Build the change's commit in the mirror and push it to the branch. Returns the
    commit, the same each time for the same approved change."""
    mirror = settings.resolved_mirror_dir()
    if not await _has_commit(mirror, change.base_commit):
        await refresh_mirror(settings, app=app)
    async with mirror_lock(mirror):
        commit = await _build_commit(mirror, ticket, change)
        await git_with_token(
            "push", "--quiet", "--force", "--", settings.resolved_github_git_url(),
            f"{commit}:refs/heads/{branch}", cwd=mirror, token=await app.token(),
        )  # fmt: skip
    return commit


async def _has_commit(mirror: Path, commit: str) -> bool:
    if not (mirror / "HEAD").is_file():
        return False
    try:
        await git_with_token("cat-file", "-e", f"{commit}^{{commit}}", cwd=mirror, token=None)
    except GitError:
        return False
    return True


async def _build_commit(mirror: Path, ticket: Ticket, change: ApprovedChange) -> str:
    """The change as one commit on its base, built with a temporary index so the bare
    mirror needs no working tree. Author, committer and dates are fixed."""
    when = change.created_at.isoformat()
    identity = {
        "GIT_AUTHOR_NAME": AUTHOR[0],
        "GIT_AUTHOR_EMAIL": AUTHOR[1],
        "GIT_AUTHOR_DATE": when,
        "GIT_COMMITTER_NAME": AUTHOR[0],
        "GIT_COMMITTER_EMAIL": AUTHOR[1],
        "GIT_COMMITTER_DATE": when,
    }
    with tempfile.TemporaryDirectory(prefix="cuttlefish-index-") as folder:
        env = {"GIT_INDEX_FILE": str(Path(folder) / "index")}

        async def run(*args: str, input: bytes | None = None) -> str:
            return await git_with_token(
                *args, cwd=mirror, token=None, input=input, env=env | identity
            )

        await run("read-tree", change.base_commit)
        if change.diff.strip():
            await run("apply", "--cached", "--whitespace=nowarn", input=change.diff)
        tree = (await run("write-tree")).strip()
        message = f"{_title(ticket)}\n\n{change.summary}\n\nCuttlefish ticket #{ticket.id}\n"
        return (
            await run("commit-tree", tree, "-p", change.base_commit, input=message.encode())
        ).strip()


async def _find_or_create(app: GitHubApp, branch: str, title: str, body: str) -> dict[str, Any]:
    """The pull request from `branch`, created if GitHub has none yet."""
    owner = app.repository.split("/", 1)[0]
    found = await app.json(
        "GET",
        f"/repos/{app.repository}/pulls",
        params={"head": f"{owner}:{branch}", "state": "all", "per_page": 1},
    )
    if found:
        return found[0]
    base = await app.default_branch()
    payload = {"title": title, "head": branch, "base": base, "body": body, "draft": False}
    try:
        return await app.json("POST", f"/repos/{app.repository}/pulls", json=payload)
    except GitHubError as error:
        if error.status_code != 422:
            raise
        # "A pull request already exists": created by a round that crashed just after.
        found = await app.json(
            "GET",
            f"/repos/{app.repository}/pulls",
            params={"head": f"{owner}:{branch}", "state": "all", "per_page": 1},
        )
        if not found:
            raise
        return found[0]


def _title(ticket: Ticket) -> str:
    title = " ".join(str(ticket.intake.get("title") or f"Ticket {ticket.id}").split())
    if len(title) > TITLE_CHARS:
        title = title[: TITLE_CHARS - 1] + "…"
    return f"Fix: {title}"


def pull_request_body(
    ticket_id: int,
    change: ApprovedChange,
    test: AcceptanceTest,
    cost: Decimal,
    owner: OwnerSettings,
    portal: str,
) -> str:
    """The pull request's description (7.7)."""
    link = f"{portal.rstrip('/')}/tickets/{ticket_id}"
    parts: list[str] = []
    if change.large:
        parts.append(
            "> [!WARNING]\n"
            f"> **Large change: {change.files_changed} files and {change.lines_changed} lines "
            "changed**, more than the usual limit of "
            f"{owner.large_change_files} files or {owner.large_change_lines} lines (not counting "
            "the acceptance test). Review it carefully: a large fix for a small bug can mean "
            "rewritten or removed behaviour that the tests don't cover."
        )
    fence = "`" * max(3, _longest_backtick_run(test.content) + 1)
    language = Path(test.path).suffix.lstrip(".")
    parts += [
        "## Summary",
        change.summary or "No summary was given.",
        "## Acceptance test",
        f"`{test.path}` failed on the code before this change and passes with it. It stays "
        "in the app's suite, so CI guards against the bug coming back.",
        f"{fence}{language}\n{test.content.rstrip()}\n{fence}",
        "## Details",
        f"- Ticket, with its activity timeline: {link}\n"
        f"- Total cost: ${cost:.2f}\n"
        f"- Size: {change.files_changed} files and {change.lines_changed} lines changed, "
        "not counting the acceptance test\n"
        f"- Verified on {change.base_commit[:12]}: the acceptance test, the full test suite, "
        "lint and type checks",
        "Opened by Cuttlefish after the fix was approved. Merging it is up to you.",
    ]
    return "\n\n".join(parts) + "\n"


def _longest_backtick_run(text: str) -> int:
    return max((len(run) for run in re.findall(r"`+", text)), default=0)
