"""How the loop handles the ways a real model stops (task 3.1): a reply cut off by the
output limit, a refusal, and a conversation too long for the context window. Every
call asks for the stage's effort and caches the conversation."""

from typing import Any

import pytest

from cuttlefish.gateway import CONTEXT_WINDOW, ModelCallSpec
from cuttlefish.gateway.fake import FakeModel, FakeReply, FakeUsage
from cuttlefish.harness.implement import implement_graph
from cuttlefish.harness.loop import CUT_OFF, user_message
from cuttlefish.harness.specify import specify_graph
from cuttlefish.harness.stage import StageContext, StageState
from cuttlefish.sandbox import FrozenTest, WorkingCopy, WritePolicy
from tests.harness.conftest import Contexts, invoke, reply, tool_use
from tests.harness.fakes import FakeBackend

FROZEN = FrozenTest.of("e2e/cuttlefish/answer.spec.ts", "test('answer is 42', () => {});\n")
FIX = reply(tool_use("edit_file", path="src/app.ts", old="41", new="42"))
FINISH = reply(tool_use("finish", summary="The answer is 42 now"))
USAGE = FakeUsage(input_tokens=100, output_tokens=1000)


def cut_off(*blocks: dict[str, object]) -> FakeReply:
    return FakeReply(content=blocks, stop_reason="max_tokens", usage=USAGE)


def refusal(category: str | None) -> FakeReply:
    return FakeReply(
        content=({"type": "text", "text": "I can't help with that."},),
        stop_reason="refusal",
        stop_details={"type": "refusal", "category": category, "explanation": None},
        usage=USAGE,
    )


async def implement(context: StageContext, copy: WorkingCopy) -> StageState:
    start = StageState(
        ticket_id=context.ticket_id, messages=[user_message("Fix it")], commit=await copy.head()
    )
    return await invoke(implement_graph(), start, context)


def outcome(state: StageState) -> tuple[str, str]:
    result = state.get("outcome")
    assert result is not None
    return result["kind"], result["summary"]


def results(message: dict[str, Any]) -> list[dict[str, Any]]:
    return [block for block in message["content"] if block["type"] == "tool_result"]


async def test_a_cut_off_tool_call_is_not_run(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    write = tool_use("write_file", path="src/app.ts", content="export const answer =")
    replies = [cut_off({"type": "text", "text": "Rewriting it."}, write), FIX, FINISH]
    async with contexts(WritePolicy.IMPLEMENT, replies, frozen_test=FROZEN) as context:
        state = await implement(context, working_copy)

    assert outcome(state)[0] == "verified"
    messages = state["messages"]
    # The cut-off reply is kept as the model sent it, and its call gets an error result.
    sent = messages[1]["content"][1]
    assert (sent["type"], sent["name"], sent["input"]) == ("tool_use", "write_file", write["input"])
    [result] = results(messages[2])
    assert result == {
        "type": "tool_result",
        "tool_use_id": sent["id"],
        "content": CUT_OFF,
        "is_error": True,
    }
    # The truncated write never happened; the later edit did.
    assert (working_copy.path / "src/app.ts").read_text() == "export const answer = 42;\n"
    assert state.get("cut_off") == 0


async def test_a_cut_off_reply_without_a_tool_call_gets_a_message(
    contexts: Contexts, working_copy: WorkingCopy
) -> None:
    replies = [cut_off({"type": "text", "text": "Let me think about"}), FIX, FINISH]
    async with contexts(WritePolicy.IMPLEMENT, replies, frozen_test=FROZEN) as context:
        state = await implement(context, working_copy)

    assert outcome(state)[0] == "verified"
    assert state["messages"][2]["role"] == "user"
    assert "output limit" in state["messages"][2]["content"]


async def test_two_cut_off_replies_in_a_row_end_the_pass(
    contexts: Contexts, backend: FakeBackend, working_copy: WorkingCopy
) -> None:
    write = tool_use("write_file", path="e2e/cuttlefish/a.spec.ts", content="test(")
    replies = [cut_off(write), cut_off(write)]
    async with contexts(WritePolicy.SPECIFY, replies, specify_try_limit=1) as context:
        start = StageState(
            ticket_id=context.ticket_id,
            messages=[user_message("Write a test")],
            commit=await working_copy.head(),
        )
        state = await invoke(specify_graph(), start, context)

    # The pass ended without `finish`, which used up Specify's only try.
    kind, summary = outcome(state)
    assert kind == "no_failing_test"
    assert backend.calls.acceptance == []  # nothing was run on the original code
    assert not (working_copy.path / "e2e/cuttlefish/a.spec.ts").exists()
    assert summary.startswith("No test that fails on the original code after 1 tries.")


@pytest.mark.parametrize(
    ("category", "expected"),
    [("cyber", "declined to continue (cyber)"), (None, "declined to continue (no category)")],
)
async def test_a_refusal_stops_the_run(
    contexts: Contexts,
    backend: FakeBackend,
    working_copy: WorkingCopy,
    category: str | None,
    expected: str,
) -> None:
    async with contexts(WritePolicy.IMPLEMENT, [FIX, refusal(category)], frozen_test=FROZEN) as c:
        state = await implement(c, working_copy)

    kind, summary = outcome(state)
    assert kind == "model_stopped"
    assert expected in summary
    assert backend.calls.verified == []  # nothing was verified


async def test_a_full_context_window_stops_the_run(
    contexts: Contexts, working_copy: WorkingCopy
) -> None:
    full = FakeReply(
        content=({"type": "text", "text": "..."},),
        stop_reason="model_context_window_exceeded",
        usage=USAGE,
    )
    async with contexts(WritePolicy.IMPLEMENT, [full], frozen_test=FROZEN) as context:
        state = await implement(context, working_copy)
    assert outcome(state) == (
        "model_stopped",
        "Stopped: the conversation filled the model's context window.",
    )


async def test_a_conversation_too_long_to_send_stops_the_run(
    contexts: Contexts,
    fake_models: list[FakeModel],
    working_copy: WorkingCopy,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with contexts(WritePolicy.IMPLEMENT, [FIX], frozen_test=FROZEN) as context:

        async def huge(spec: ModelCallSpec) -> int:
            return CONTEXT_WINDOW

        monkeypatch.setattr(fake_models[0], "count_tokens", huge)
        state = await implement(context, working_copy)

    kind, summary = outcome(state)
    assert kind == "model_stopped"
    assert "too long for the model's context window" in summary
    assert fake_models[0].calls == []


async def test_every_call_asks_for_the_effort_and_caches_the_conversation(
    contexts: Contexts, fake_models: list[FakeModel], working_copy: WorkingCopy
) -> None:
    replies = [FIX, FINISH]
    async with contexts(
        WritePolicy.IMPLEMENT, replies, frozen_test=FROZEN, effort="high"
    ) as context:
        await implement(context, working_copy)

    calls = fake_models[0].calls
    assert len(calls) == 2
    assert [(call.request.effort, call.request.cache) for call in calls] == [("high", True)] * 2
    # The prefix doesn't change between turns, so it stays cached.
    first, second = calls
    assert first.request.system == second.request.system
    assert first.request.tools == second.request.tools
    assert list(second.request.messages[: len(first.request.messages)]) == list(
        first.request.messages
    )
