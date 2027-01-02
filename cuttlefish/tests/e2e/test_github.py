"""End to end through GitHub (task 4.9): from a report to a merged pull request.

The fake model fixes the planted stand-in bug in real sandboxes, as in
`test_end_to_end.py`. Then the requester approves; the worker re-verifies the fix on
the latest code, read from the API's mirror; the API's background round opens the pull
request on the fake GitHub, pushing the branch to a local bare repository; the owner
merges it; GitHub's signed webhook arrives; and the ticket is *Merged*.

Needs Docker and the pinned stand-in, like the sandbox tests (`pytest -m docker`).
"""

import asyncio
import hashlib
import hmac
import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api import create_app
from cuttlefish.api.redaction import Redactor
from cuttlefish.config import Settings
from cuttlefish.db.models import Ticket
from cuttlefish.gateway import ModelGateway
from cuttlefish.gateway.fake import FakeModel
from cuttlefish.github.app import GitHubApp
from cuttlefish.github.background import GitHubTasks
from cuttlefish.github.mirror import refresh_mirror
from cuttlefish.harness.sandbox import DockerSandboxBackend
from cuttlefish.lifecycle.queue import enqueue
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.worker.agent import WorkerDeps, agent_step
from tests.api.conftest import BASE_URL, OWNER_ID
from tests.api.conftest import redactor as redactor
from tests.api.tokens import KEY
from tests.e2e.conftest import BUGGY, CORRECT, ROUTE, Planted
from tests.e2e.test_end_to_end import MODEL, REPORT, SCRIPT, TEST_PATH
from tests.github.fakes import API_URL, APP_ID, FakeGitHub, make_private_key, run_git
from tests.lifecycle.helpers import new_ticket

pytestmark = pytest.mark.docker

SECRET = "e2e-webhook-secret"  # noqa: S105  (made up)
REPOSITORY = "owner/standin"


async def state_of(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> State:
    async with sessions() as session:
        return (await session.get_one(Ticket, ticket_id)).state


async def test_a_report_ends_as_a_merged_pull_request(
    session_factory: async_sessionmaker[AsyncSession],
    checkpointer: AsyncPostgresSaver,
    planted: Planted,
    redactor: Redactor,
    tmp_path: Path,
) -> None:
    # "GitHub": a bare repository whose main has the planted bug, and the fake API.
    remote = tmp_path / "github" / "standin.git"
    run_git(tmp_path, "clone", "--quiet", "--bare", str(planted.repo), str(remote))
    run_git(remote, "update-ref", "refs/heads/main", planted.base)
    run_git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
    key = make_private_key()
    fake = FakeGitHub(repository=REPOSITORY, private_key=key, remote=remote)
    settings = Settings(
        github_app_id=APP_ID,
        github_app_private_key=SecretStr(key),
        github_repository=REPOSITORY,
        github_webhook_secret=SecretStr(SECRET),
        github_api_url=API_URL,
        github_git_url=str(remote),
        mirror_dir=tmp_path / "mirror.git",
        portal_url="https://cuttlefish.example",
        identity_key=SecretStr(KEY),
        session_secret=SecretStr("test-session-secret-at-least-32-bytes"),
        owner_id=OWNER_ID,
        # The worker reads the API's mirror, never GitHub (ARCHITECTURE.md 6).
        target_app_source=str(tmp_path / "mirror.git"),
        target_app_commit="HEAD",
    )
    github = GitHubApp(settings, client=fake.client(), clock=fake.clock)
    assert await refresh_mirror(settings, app=github) == planted.base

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
        settings=settings,
        stop=asyncio.Event(),
    )

    # Specify, Implement and verify, then the requester approves.
    assert await agent_step(deps)
    assert await agent_step(deps)
    assert await state_of(session_factory, ticket_id) is State.PREVIEW_READY
    async with session_factory() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        await enqueue(session, ticket, Stage.RE_VERIFY, "That fixes it", Actor.REQUESTER)
    assert await refresh_mirror(settings, app=github)  # as the approve endpoint does

    # Re-verify on the latest code, then the API opens the pull request.
    assert await agent_step(deps)
    assert await state_of(session_factory, ticket_id) is State.APPROVED
    assert await GitHubTasks(session_factory, github).open_round() == 1
    [pull] = fake.pulls.values()
    branch = "refs/heads/cuttlefish/ticket-1"
    assert pull["head"]["ref"] == "cuttlefish/ticket-1"
    assert run_git(remote, "rev-parse", f"{branch}~1") == planted.base
    fixed = run_git(remote, "show", f"{branch}:{ROUTE}")
    assert CORRECT in fixed
    assert BUGGY not in fixed
    assert run_git(remote, "show", f"{branch}:{TEST_PATH}")  # the acceptance test goes too
    assert "https://cuttlefish.example/tickets/1" in pull["body"]

    # The owner merges it; GitHub tells the API.
    fake.merge(1)
    app = create_app(
        settings, sessions=session_factory, redactor=redactor, github=github, github_tasks=False
    )
    body = json.dumps(fake.webhook(1)).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client,
    ):
        response = await client.post(
            "/api/github/webhook",
            content=body,
            headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": signature},
        )
    assert response.status_code == 204
    assert await state_of(session_factory, ticket_id) is State.MERGED
    await github.aclose()
