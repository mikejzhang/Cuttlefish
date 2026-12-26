"""Fixtures for worker tests: the harness's fake sandbox and small target app, a fake
model, and the worker's dependencies built over them."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path

import pytest
from anthropic.types import Message
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.config import Settings
from cuttlefish.gateway import ModelCallSpec, ModelGateway
from cuttlefish.gateway.fake import FakeModel, FakeReply
from cuttlefish.worker.agent import WorkerDeps

# Fixtures shared with the harness tests, re-exported so pytest finds them here too.
from tests.harness.conftest import MODEL
from tests.harness.conftest import app_repo as app_repo
from tests.harness.conftest import backend as backend
from tests.harness.conftest import checkpointer as checkpointer
from tests.harness.conftest import workspaces as workspaces
from tests.harness.fakes import FakeBackend

type Hook = Callable[[], Awaitable[None]]
type MakeDeps = Callable[..., tuple[WorkerDeps, FakeModel]]


class HookedModel(FakeModel):
    """A fake model that runs `hook` during its `at`-th call, after the reply is made:
    as if the owner acted while that model call was in flight."""

    def __init__(
        self, model: str, stages: Mapping[str, Sequence[FakeReply]], at: int, hook: Hook
    ) -> None:
        super().__init__(model, stages)
        self._at = at
        self._hook = hook

    async def create(self, call: ModelCallSpec) -> Message:
        message = await super().create(call)
        if len(self.calls) == self._at:
            await self._hook()
        return message


@pytest.fixture
def make_deps(
    session_factory: async_sessionmaker[AsyncSession],
    backend: FakeBackend,
    checkpointer: AsyncPostgresSaver,
    app_repo: Path,
) -> MakeDeps:
    def make(
        stages: Mapping[str, Sequence[FakeReply]],
        *,
        hook_at: int = 0,
        hook: Hook | None = None,
        **settings: object,
    ) -> tuple[WorkerDeps, FakeModel]:
        fake = HookedModel(MODEL, stages, hook_at, hook) if hook else FakeModel(MODEL, stages)
        deps = WorkerDeps(
            sessions=session_factory,
            gateway=ModelGateway(fake, MODEL, session_factory, max_output_tokens=1000),
            backend=backend,
            checkpointer=checkpointer,
            settings=Settings(
                target_app_source=str(app_repo),
                worker_poll_seconds=0.05,
                **settings,  # pyright: ignore[reportArgumentType]
            ),
            stop=asyncio.Event(),
        )
        return deps, fake

    return make


# --- Traces ------------------------------------------------------------------------------

_EXPORTER = InMemorySpanExporter()
_WATCHED: set[int] = set()  # the providers the exporter was added to


@pytest.fixture
def spans() -> InMemorySpanExporter:
    """Every span the code under test finishes, through the process's global tracer.

    The worker and the harness use `get_tracer()`, the global provider, which can only
    be set once per process: the first test to ask installs one, and the in-memory
    exporter is added to whichever provider is global. Each test starts with it empty.
    """
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    if id(provider) not in _WATCHED:
        provider.add_span_processor(SimpleSpanProcessor(_EXPORTER))
        _WATCHED.add(id(provider))
    _EXPORTER.clear()
    return _EXPORTER
