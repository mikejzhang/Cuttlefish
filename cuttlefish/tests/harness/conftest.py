"""Fixtures for harness tests: a small target app in git, its working copy, and the
fake sandbox backend. No Docker, and no real model."""

import subprocess
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import cast

import psycopg
import pytest
import pytest_asyncio
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph  # pyright: ignore[reportMissingTypeStubs]
from psycopg import sql
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.base import LANGGRAPH_TABLES
from cuttlefish.gateway import Effort, ModelGateway
from cuttlefish.gateway.fake import FakeModel, FakeReply, FakeUsage
from cuttlefish.harness.checkpoints import libpq_url, open_checkpointer
from cuttlefish.harness.stage import StageContext, StageState
from cuttlefish.harness.tools import ToolLimits
from cuttlefish.sandbox import FrozenTest, WorkingCopy, WritePolicy, create_working_copy
from tests.harness.fakes import FakeBackend
from tests.lifecycle.helpers import new_ticket

MODEL = "claude-opus-5-5"

STANDIN_CONFIG = Path(__file__).parents[1] / "sandbox" / "data" / "standin.cuttlefish.yml"

APP_FILES = {
    ".cuttlefish.yml": STANDIN_CONFIG.read_text(),
    "package.json": "{}\n",
    "src/app.ts": "export const answer = 41;\n",
    "src/db/schema.ts": "export const tables = [];\n",
    "tests/app.test.ts": "test('answer', () => expect(answer).toBe(41));\n",
    "e2e/flow.spec.ts": "test('flow', async () => {});\n",
}


def run_git(repo: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603  (fixed git commands in tests)
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture(autouse=True)
def workspaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "workspaces"
    monkeypatch.setenv("CUTTLEFISH_WORKSPACES_DIR", str(folder))
    return folder


@pytest.fixture
def app_repo(tmp_path: Path) -> Path:
    """A target app repository with one commit."""
    repo = tmp_path / "app"
    for name, content in APP_FILES.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    run_git(repo, "init", "--quiet", "--initial-branch=main")
    run_git(repo, "config", "user.name", "Test")
    run_git(repo, "config", "user.email", "test@localhost")
    run_git(repo, "add", "--all")
    run_git(repo, "commit", "--quiet", "-m", "The app")
    return repo


@pytest_asyncio.fixture
async def working_copy(app_repo: Path) -> WorkingCopy:
    return await create_working_copy(1, str(app_repo), "main")


@pytest.fixture
def backend() -> FakeBackend:
    return FakeBackend()


# --- Stage runs --------------------------------------------------------------------------

type Contexts = Callable[..., AbstractAsyncContextManager[StageContext]]


type Graph = CompiledStateGraph[StageState, StageContext, StageState, StageState]


async def invoke(
    graph: Graph,
    state: StageState | None,
    context: StageContext,
    config: RunnableConfig | None = None,
) -> StageState:
    """Run a stage graph to the end (or resume it, with `state` None). LangGraph's own
    `ainvoke` is untyped, hence the cast."""
    result = await graph.ainvoke(state, config, context=context)  # pyright: ignore[reportUnknownMemberType]
    return cast(StageState, result)


def tool_use(name: str, **tool_input: object) -> dict[str, object]:
    return {"type": "tool_use", "name": name, "input": tool_input}


def reply(*blocks: dict[str, object]) -> FakeReply:
    return FakeReply(content=blocks, usage=FakeUsage(input_tokens=100, output_tokens=20))


@pytest_asyncio.fixture
async def ticket_id(session_factory: async_sessionmaker[AsyncSession]) -> int:
    async with session_factory() as session, session.begin():
        ticket = await new_ticket(session)
    assert ticket.id == 1  # the working copy fixture is for ticket 1
    return ticket.id


@pytest.fixture
def fake_models() -> list[FakeModel]:
    """Every fake model `contexts` made in the test, for checking the calls it got."""
    return []


@pytest.fixture
def contexts(
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
    working_copy: WorkingCopy,
    ticket_id: int,
    fake_models: list[FakeModel],
) -> Contexts:
    """Build a stage's context over a fake model with the given replies."""

    @asynccontextmanager
    async def make(
        policy: WritePolicy,
        replies: list[FakeReply],
        *,
        frozen_test: FrozenTest | None = None,
        turn_limit: int = 10,
        specify_try_limit: int = 3,
        attempt_limit: int = 3,
        effort: Effort | None = None,
    ) -> AsyncGenerator[StageContext]:
        stage = "specify" if policy is WritePolicy.SPECIFY else "implement"
        fake = FakeModel(MODEL, {stage: replies})
        fake_models.append(fake)
        gateway = ModelGateway(fake, MODEL, session_factory, max_output_tokens=1000)
        async with backend.start_sandbox(working_copy, policy) as sandbox:
            yield StageContext(
                ticket_id=ticket_id,
                gateway=gateway,
                sessions=session_factory,
                backend=backend,
                copy=working_copy,
                sandbox=sandbox,
                system="test instructions",
                limits=ToolLimits(output_chars=5000, command_timeout_s=60),
                turn_limit=turn_limit,
                specify_try_limit=specify_try_limit,
                attempt_limit=attempt_limit,
                frozen_test=frozen_test,
                effort=effort,
            )

    return make


@pytest_asyncio.fixture
async def checkpointer(database_url: URL) -> AsyncGenerator[AsyncPostgresSaver]:
    """LangGraph's Postgres checkpointer on the test database, with no checkpoints."""
    url = database_url.render_as_string(hide_password=False)
    async with open_checkpointer(url) as saver:
        tables = sorted(LANGGRAPH_TABLES - {"checkpoint_migrations"})
        truncate = sql.SQL("TRUNCATE {}").format(sql.SQL(", ").join(map(sql.Identifier, tables)))
        async with await psycopg.AsyncConnection.connect(libpq_url(url), autocommit=True) as conn:
            await conn.execute(truncate)
        yield saver
