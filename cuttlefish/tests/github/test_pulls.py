"""Opening the pull request for an approved ticket (spec 7.7, task 4.9), on the fake
GitHub: its REST API in memory, and a local bare repository as the remote."""

import asyncio
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings
from cuttlefish.db.models import PullRequest, PullRequestStatus, TimelineEvent, Visibility
from cuttlefish.github.app import GitHubApp
from cuttlefish.github.background import GitHubTasks
from cuttlefish.github.mirror import refresh_mirror
from cuttlefish.github.pulls import open_pull_request
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import State
from tests.github.approved import SUMMARY, TEST, TITLE, approved_ticket, ticket_state
from tests.github.fakes import FakeGitHub, run_git


async def pull_rows(sessions: async_sessionmaker[AsyncSession]) -> list[PullRequest]:
    async with sessions() as session:
        return list(await session.scalars(select(PullRequest)))


async def test_an_approved_ticket_gets_one_pull_request_with_everything_in_7_7(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    approved = await approved_ticket(session_factory, remote[0], tmp_path / "work")

    row = await open_pull_request(session_factory, github_app, approved.ticket_id)

    assert row is not None
    assert (row.status, row.number, row.branch) == (
        PullRequestStatus.OPEN,
        1,
        "cuttlefish/ticket-1",
    )
    [pull] = fake_github.pulls.values()
    assert pull["title"] == f"Fix: {TITLE}"
    assert (pull["head"]["ref"], pull["base"]["ref"]) == ("cuttlefish/ticket-1", "main")
    body = pull["body"]
    assert SUMMARY in body
    assert TEST.content.strip() in body  # the acceptance test
    assert "https://cuttlefish.example/tickets/1" in body  # the ticket and its timeline
    assert "Total cost: $1.23" in body
    assert "Large change" not in body
    # The branch holds the change as one commit on the approved base.
    branch = "refs/heads/cuttlefish/ticket-1"
    assert run_git(remote[0], "rev-parse", f"{branch}~1") == approved.base
    assert run_git(remote[0], "rev-parse", branch) == row.head_commit == pull["head"]["sha"]
    assert "answer = 42" in run_git(remote[0], "show", f"{branch}:src/app.ts")
    assert run_git(remote[0], "show", f"{branch}:{TEST.path}") == TEST.content.strip()
    assert run_git(remote[0], "log", "-1", "--format=%an", branch) == "Cuttlefish"
    # The ticket page hears about it.
    async with session_factory() as session:
        [event] = await session.scalars(
            select(TimelineEvent).where(TimelineEvent.kind == "pull_request_opened")
        )
    assert event.visibility is Visibility.REQUESTER
    assert event.data["url"] == pull["html_url"]


async def test_a_large_change_is_flagged_at_the_top_of_the_pull_request(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    approved = await approved_ticket(session_factory, remote[0], tmp_path / "work", large=True)

    row = await open_pull_request(session_factory, github_app, approved.ticket_id)

    assert row is not None
    assert row.large
    body = fake_github.pulls[1]["body"]
    assert body.startswith("> [!WARNING]\n> **Large change: 1 files and 2 lines changed**")
    assert "5 files or 150 lines" in body


async def test_a_failure_after_the_push_is_finished_by_the_next_round_without_a_second(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    approved = await approved_ticket(session_factory, remote[0], tmp_path / "work")
    await refresh_mirror(github_app.settings)  # so the push needs no API call
    await github_app.token()
    fake_github.fail_with = 502  # GitHub's API fails after the branch is pushed

    with pytest.raises(Exception, match="502"):
        await open_pull_request(session_factory, github_app, approved.ticket_id)
    [row] = await pull_rows(session_factory)
    assert row.status is PullRequestStatus.OPENING
    pushed = run_git(remote[0], "rev-parse", "refs/heads/cuttlefish/ticket-1")

    fake_github.fail_with = None
    row = await open_pull_request(session_factory, github_app, approved.ticket_id)

    assert row is not None
    assert row.status is PullRequestStatus.OPEN
    assert row.head_commit == pushed  # built again, the same commit
    assert len(fake_github.pulls) == 1


async def test_a_crash_after_creating_it_adopts_the_existing_pull_request(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    approved = await approved_ticket(session_factory, remote[0], tmp_path / "work")
    await open_pull_request(session_factory, github_app, approved.ticket_id)
    # As if the API died after GitHub created it, before the row was updated.
    async with session_factory() as session, session.begin():
        row = await session.scalar(select(PullRequest))
        assert row is not None
        row.status, row.number, row.url = PullRequestStatus.OPENING, None, None

    again = await open_pull_request(session_factory, github_app, approved.ticket_id)

    assert again is not None
    assert (again.status, again.number) == (PullRequestStatus.OPEN, 1)
    assert len(fake_github.pulls) == 1


async def test_two_rounds_at_once_open_one_pull_request(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    approved = await approved_ticket(session_factory, remote[0], tmp_path / "work")

    await asyncio.gather(
        *(open_pull_request(session_factory, github_app, approved.ticket_id) for _ in range(3))
    )

    assert len(fake_github.pulls) == 1
    [row] = await pull_rows(session_factory)
    assert row.status is PullRequestStatus.OPEN


async def test_pull_requests_wait_while_the_pipeline_is_paused(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    await approved_ticket(session_factory, remote[0], tmp_path / "work")
    tasks = GitHubTasks(session_factory, github_app)
    async with session_factory() as session, session.begin():
        (await load_owner_settings(session)).paused = True

    assert await tasks.open_round() == 0
    assert fake_github.pulls == {}

    async with session_factory() as session, session.begin():
        (await load_owner_settings(session)).paused = False
    assert await tasks.open_round() == 1
    assert await tasks.open_round() == 0  # never a second


async def test_the_mirror_is_refreshed_when_it_lacks_the_approved_base(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    approved = await approved_ticket(session_factory, remote[0], tmp_path / "work")
    assert not github_app.settings.resolved_mirror_dir().exists()

    await open_pull_request(session_factory, github_app, approved.ticket_id)

    assert await refresh_mirror(github_app.settings) == approved.base
    assert len(fake_github.pulls) == 1


async def test_the_total_cost_in_the_body_is_the_tickets_spend(
    session_factory: async_sessionmaker[AsyncSession],
    github_app: GitHubApp,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    approved = await approved_ticket(
        session_factory, remote[0], tmp_path / "work", cost=Decimal("0.004")
    )

    await open_pull_request(session_factory, github_app, approved.ticket_id)

    assert "Total cost: $0.00" in fake_github.pulls[1]["body"]


async def test_the_background_task_opens_and_follows_pull_requests_by_itself(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    fake_github: FakeGitHub,
    remote: tuple[Path, str],
    tmp_path: Path,
) -> None:
    fast = settings.model_copy(update={"github_poll_seconds": 0.05, "github_sync_seconds": 0.05})
    app = GitHubApp(fast, client=fake_github.client(), clock=fake_github.clock)
    approved = await approved_ticket(session_factory, remote[0], tmp_path / "work")
    tasks = GitHubTasks(session_factory, app)
    tasks.start()
    try:
        async with asyncio.timeout(20):
            while not fake_github.pulls:  # noqa: ASYNC110  (the fake is in memory)
                await asyncio.sleep(0.02)
            fake_github.merge(1)  # no webhook: the sync round notices
            while await ticket_state(session_factory, approved.ticket_id) is not State.MERGED:  # noqa: ASYNC110  (the state is in the database)
                await asyncio.sleep(0.02)
    finally:
        await tasks.stop()
        await app.aclose()
    assert len(fake_github.pulls) == 1
