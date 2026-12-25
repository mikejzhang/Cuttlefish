"""What a stage run gives the real model, and what it does when the model stops
(task 3.1): the cached system prompt with the repository overview, the stage's effort,
the owner's note (interface A), one trace per stage run (interface D), and a refusal
ending the ticket as Failed."""

from typing import Any

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.gateway.fake import FakeModel, FakeReply, FakeUsage
from cuttlefish.harness.prompts import IMPLEMENT_SYSTEM, SPECIFY_SYSTEM
from cuttlefish.lifecycle.queue import enqueue
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.worker.agent import agent_step
from tests.harness.conftest import APP_FILES
from tests.lifecycle.helpers import new_ticket
from tests.worker.conftest import MakeDeps
from tests.worker.test_agent import (
    FINISH_FIX,
    FIX,
    SPECIFY_REPLIES,
    set_owner,
    states,
    ticket,
)
from tests.worker.test_agent import (
    queued as queued,
)

S = State
REFUSAL = FakeReply(
    content=({"type": "text", "text": "I can't continue with this."},),
    stop_reason="refusal",
    stop_details={"type": "refusal", "category": "cyber", "explanation": None},
    usage=FakeUsage(input_tokens=100, output_tokens=5),
)
NOTE = "The title is wrong, not the date: check src/app.ts first."


def trace_of(span: ReadableSpan) -> int:
    assert span.context is not None
    return span.context.trace_id


def first_message(fake: FakeModel, stage: str) -> str:
    call = next(call for call in fake.calls if call.stage == stage)
    content = call.request.messages[0]["content"]
    assert isinstance(content, str)
    return content


def system(fake: FakeModel, index: int) -> list[dict[str, Any]]:
    blocks = fake.calls[index].request.system
    assert isinstance(blocks, list)
    return [dict(block) for block in blocks]


async def test_the_system_prompt_is_the_instructions_then_a_cached_overview(
    make_deps: MakeDeps, queued: int
) -> None:
    deps, fake = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]})
    assert await agent_step(deps)
    assert await agent_step(deps)

    specify, implement = system(fake, 0), system(fake, len(SPECIFY_REPLIES))
    assert specify[0] == {"type": "text", "text": SPECIFY_SYSTEM}
    assert implement[0] == {"type": "text", "text": IMPLEMENT_SYSTEM}
    # The overview is the same for both stages, and the cache breakpoint follows it.
    assert specify[1] == implement[1]
    overview = specify[1]
    assert overview["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in specify[0]
    for path in APP_FILES:
        assert f"\n{path}" in overview["text"]
    assert "Acceptance tests folder: e2e/cuttlefish" in overview["text"]
    assert f"## Files ({len(APP_FILES)})" in overview["text"]
    # Every call of a stage sends the same prefix, with the stage's effort.
    assert all(call.request.system == fake.calls[0].request.system for call in fake.calls[:2])
    assert {(call.request.effort, call.request.cache) for call in fake.calls} == {("high", True)}


async def test_a_long_file_list_is_cut_short(make_deps: MakeDeps, queued: int) -> None:
    deps, fake = make_deps({"specify": SPECIFY_REPLIES}, repo_overview_files=2)
    assert await agent_step(deps)
    overview = system(fake, 0)[1]["text"]
    assert f"## Files ({len(APP_FILES)})" in overview
    assert f"... and {len(APP_FILES) - 2} more files; use list_files" in overview


async def test_the_prefix_is_unchanged_when_a_run_resumes(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    async def pause() -> None:
        await set_owner(session_factory, paused=True)

    deps, fake = make_deps({"specify": SPECIFY_REPLIES}, hook_at=1, hook=pause)
    assert await agent_step(deps)  # paused after the first call
    await set_owner(session_factory, paused=False)
    assert await agent_step(deps)  # resumed from its checkpoint

    first, resumed = fake.calls
    assert first.request.system == resumed.request.system
    assert first.request.tools == resumed.request.tools
    assert resumed.request.messages[0] == first.request.messages[0]


async def test_a_refusal_fails_the_ticket_while_specifying(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    deps, _ = make_deps({"specify": [REFUSAL]})
    assert await agent_step(deps)

    failed = await ticket(session_factory, queued)
    assert failed.state is S.FAILED
    assert (await states(session_factory, queued))[-2:] == [S.SPECIFYING, S.FAILED]


async def test_a_refusal_fails_the_ticket_while_implementing(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession], queued: int
) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, REFUSAL]})
    assert await agent_step(deps)
    assert await agent_step(deps)

    assert (await ticket(session_factory, queued)).state is S.FAILED
    assert (await states(session_factory, queued))[-2:] == [S.IMPLEMENTING, S.FAILED]


async def test_the_owners_note_reaches_the_first_message(
    make_deps: MakeDeps, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with session_factory() as session, session.begin():
        owned = await new_ticket(session)
        owned = await transition(session, owned, S.TRIAGING, "Triage", Actor.SYSTEM)
        owned = await transition(session, owned, S.DUPLICATE, "Same as #7", Actor.SYSTEM)
        owned = await enqueue(session, owned, Stage.SPECIFY, NOTE, Actor.OWNER)  # override
    deps, fake = make_deps({"specify": SPECIFY_REPLIES})

    assert await agent_step(deps)

    message = first_message(fake, "specify")
    assert f"<owner_note>\n{NOTE}\n</owner_note>" in message
    assert message.index("</report>") < message.index("<owner_note>")


async def test_a_system_queue_carries_no_note(make_deps: MakeDeps, queued: int) -> None:
    deps, fake = make_deps({"specify": SPECIFY_REPLIES})
    assert await agent_step(deps)
    assert "owner_note" not in first_message(fake, "specify")


async def test_each_stage_run_is_the_root_of_its_own_trace(
    make_deps: MakeDeps, spans: InMemorySpanExporter, queued: int
) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]})
    assert await agent_step(deps)
    assert await agent_step(deps)

    finished = spans.get_finished_spans()
    roots = [span for span in finished if span.parent is None]
    assert [root.name for root in roots] == ["stage specify", "stage implement"]
    assert [dict(root.attributes or {}) for root in roots] == [
        {"cuttlefish.ticket_id": queued, "cuttlefish.stage": "specify", "cuttlefish.run": 1},
        {"cuttlefish.ticket_id": queued, "cuttlefish.stage": "implement", "cuttlefish.run": 1},
    ]
    assert trace_of(roots[0]) != trace_of(roots[1])
    # Every other span (nodes, tool runs, model calls) belongs to one of the two traces.
    traces = {trace_of(root) for root in roots}
    assert all(trace_of(span) in traces for span in finished)
    model_calls = [span for span in finished if span.name.startswith("chat ")]
    assert len(model_calls) == len(SPECIFY_REPLIES) + 2


async def test_a_resumed_run_starts_a_new_trace(
    make_deps: MakeDeps,
    session_factory: async_sessionmaker[AsyncSession],
    spans: InMemorySpanExporter,
    queued: int,
) -> None:
    async def pause() -> None:
        await set_owner(session_factory, paused=True)

    deps, _ = make_deps({"specify": SPECIFY_REPLIES}, hook_at=1, hook=pause)
    assert await agent_step(deps)
    await set_owner(session_factory, paused=False)
    assert await agent_step(deps)

    roots = [span for span in spans.get_finished_spans() if span.parent is None]
    assert [(root.name, (root.attributes or {})["cuttlefish.run"]) for root in roots] == [
        ("stage specify", 1),
        ("stage specify", 1),
    ]
    assert trace_of(roots[0]) != trace_of(roots[1])
