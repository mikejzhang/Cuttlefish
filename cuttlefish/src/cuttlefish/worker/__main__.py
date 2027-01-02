"""`cuttlefish-worker` (or `python -m cuttlefish.worker`): the worker process.

It runs its loops side by side (ARCHITECTURE.md 10): the **agent loop**, one ticket at
a time through the agent stages; the **triage loop**, new reports right away; the
**decision loop**, rejection comments right away; and the **preview loop**, which
starts, expires and stops previews (spec 7.6). The preview loop runs only when given a
preview backend, as `cuttlefish-worker` is, so tests and the evaluation, which run the
worker too, start no previews. The timer loop comes in milestone 5.

On SIGTERM or SIGINT it stops cleanly: the current stage halts before its next node,
with its checkpoint saved, and the next start resumes it.
"""

import asyncio
import contextlib
import logging
import signal

from cuttlefish.config import Settings, get_settings
from cuttlefish.db import create_engine, create_session_factory
from cuttlefish.gateway import ModelGateway, make_client
from cuttlefish.harness.checkpoints import open_checkpointer
from cuttlefish.harness.sandbox import DockerSandboxBackend, SandboxBackend
from cuttlefish.previews.backend import DockerPreviewBackend, PreviewBackend
from cuttlefish.tracing import setup_tracing
from cuttlefish.worker.agent import WorkerDeps, agent_step
from cuttlefish.worker.decisions import decision_step
from cuttlefish.worker.faults import FaultWatch
from cuttlefish.worker.previews import PreviewDeps, preview_step
from cuttlefish.worker.triage import triage_step

__all__ = ["main", "run_worker", "serve"]

logger = logging.getLogger("cuttlefish.worker")
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


async def run_worker(
    settings: Settings,
    *,
    backend: SandboxBackend | None = None,
    stop: asyncio.Event | None = None,
    previews: PreviewBackend | None = None,
) -> None:
    """Run the loops until `stop` is set. `backend` defaults to Docker sandboxes; the
    preview loop runs only with `previews`."""
    engine = create_engine(settings.database_url)
    sessions = create_session_factory(engine)
    client, model = make_client(settings)
    gateway = ModelGateway(client, model, sessions, max_output_tokens=settings.max_output_tokens)
    try:
        async with open_checkpointer(settings.database_url) as checkpointer:
            deps = WorkerDeps(
                sessions=sessions,
                gateway=gateway,
                backend=backend or DockerSandboxBackend(),
                checkpointer=checkpointer,
                settings=settings,
                stop=stop or asyncio.Event(),
            )
            logger.info("Worker started, model %s", model)
            loops = [_agent_loop(deps), _triage_loop(deps), _decision_loop(deps)]
            if previews is not None:
                loops.append(_preview_loop(deps, PreviewDeps(sessions, previews, settings)))
            await asyncio.gather(*loops)
    finally:
        await engine.dispose()
    logger.info("Worker stopped")


async def _agent_loop(deps: WorkerDeps, watch: FaultWatch | None = None) -> None:
    watch = watch or FaultWatch()
    while not deps.stop.is_set():
        try:
            worked = await agent_step(deps)
            watch.reset()
        except Exception as error:
            # The ticket stays in its stage; the next round resumes it from its checkpoint,
            # until it has made no progress for the owner's time limit (spec 7.4).
            logger.exception("The agent loop failed; trying again shortly")
            worked = False
            try:
                worked = await watch.after_error(deps, error)  # if failed, the next one starts
            except Exception:
                logger.exception("Couldn't check whether the ticket's work is stuck")
        if not worked:
            await _wait(deps)


async def _triage_loop(deps: WorkerDeps) -> None:
    skip: set[int] = set()
    while not deps.stop.is_set():
        try:
            worked = await triage_step(deps, skip)
        except Exception:
            logger.exception("The triage loop failed; trying again shortly")
            worked = False
        if not worked:
            await _wait(deps)


async def _decision_loop(deps: WorkerDeps) -> None:
    while not deps.stop.is_set():
        try:
            worked = await decision_step(deps)
        except Exception:
            # The comment stays waiting; the next round tries it again (spec 7.7).
            logger.exception("The decision loop failed; trying again shortly")
            worked = False
        if not worked:
            await _wait(deps)


async def _preview_loop(deps: WorkerDeps, previews: PreviewDeps) -> None:
    # Never paused: previews carry on while the pipeline is paused (7.9).
    while not deps.stop.is_set():
        try:
            worked = await preview_step(previews)
        except Exception:
            logger.exception("The preview loop failed; trying again shortly")
            worked = False
        if not worked:
            await _wait(deps)


async def _wait(deps: WorkerDeps) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(deps.stop.wait(), deps.settings.worker_poll_seconds)


async def serve(
    settings: Settings,
    *,
    backend: SandboxBackend | None = None,
    previews: PreviewBackend | None = None,
) -> None:
    """Run the worker until SIGTERM or SIGINT, then stop cleanly."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    await run_worker(settings, backend=backend, stop=stop, previews=previews)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    setup_tracing("cuttlefish-worker")
    asyncio.run(serve(get_settings(), previews=DockerPreviewBackend()))


if __name__ == "__main__":
    main()
