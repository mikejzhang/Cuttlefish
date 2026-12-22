"""LangGraph's Postgres checkpointer, on Cuttlefish's own database (ARCHITECTURE.md 4.2, 7).

The checkpointer creates and migrates its own tables (`setup()`); Alembic leaves them
alone (`cuttlefish.db.base.LANGGRAPH_TABLES`). Checkpoints are the agent's memory, not
product data: losing them costs at most a stage's progress, never ticket state or
spend (ARCHITECTURE.md 1, principle 3).

    async with open_checkpointer(settings.database_url) as checkpointer:
        graph = implement_graph(checkpointer)
        state = await latest_state(graph, thread_id(42, "implement", 1))
"""

# LangGraph ships without type information, so its calls look partly unknown.
# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import make_url

from cuttlefish.harness.stage import StageContext, StageState

__all__ = ["checkpoint_config", "latest_state", "libpq_url", "open_checkpointer"]


def libpq_url(database_url: str) -> str:
    """The SQLAlchemy URL (`postgresql+psycopg://…`) as psycopg's own connection string."""
    url = make_url(database_url).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


@asynccontextmanager
async def open_checkpointer(database_url: str) -> AsyncGenerator[AsyncPostgresSaver]:
    """A checkpointer on `database_url`, with its tables created if they are missing."""
    async with AsyncPostgresSaver.from_conn_string(libpq_url(database_url)) as saver:
        await saver.setup()
        yield saver


def checkpoint_config(thread: str) -> RunnableConfig:
    return {"configurable": {"thread_id": thread}}


async def latest_state(
    graph: CompiledStateGraph[StageState, StageContext, StageState, StageState], thread: str
) -> StageState | None:
    """The thread's state at its latest checkpoint, or None if it has none."""
    snapshot = await graph.aget_state(checkpoint_config(thread))
    if not snapshot.values:
        return None
    return snapshot.values  # pyright: ignore[reportReturnType]
