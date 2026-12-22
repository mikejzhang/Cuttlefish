"""The scripted fake model, which every harness and worker test relies on."""

from pathlib import Path

import pytest
from anthropic.types import MessageParam

from cuttlefish.config import Settings
from cuttlefish.gateway import ModelCallSpec, ModelRequest, make_client
from cuttlefish.gateway.fake import FakeModel, FakeReply, FakeScriptExhausted, FakeUsage

SCRIPT = """
model: claude-opus-5-5
stages:
  specify:
    - content:
        - {type: text, text: Reading the page first.}
        - {type: tool_use, name: read_file, input: {path: src/page.tsx}}
    - content:
        - {type: text, text: Done.}
      usage: {input_tokens: 1200, output_tokens: 80}
"""


def spec(messages: list[MessageParam], stage: str = "specify") -> ModelCallSpec:
    return ModelCallSpec(
        model="claude-opus-5-5", stage=stage, max_tokens=100, request=ModelRequest(messages)
    )


USER: MessageParam = {"role": "user", "content": "Fix the bug"}


@pytest.fixture
def fake(tmp_path: Path) -> FakeModel:
    path = tmp_path / "script.yml"
    path.write_text(SCRIPT)
    return FakeModel.from_file(path)


async def test_replies_follow_the_number_of_assistant_turns(fake: FakeModel) -> None:
    first = await fake.create(spec([USER]))
    assert first.stop_reason == "tool_use"
    assert first.content[1].type == "tool_use"
    assert first.content[1].id == "toolu_specify_0_1"
    assert first.content[1].input == {"path": "src/page.tsx"}

    history: list[MessageParam] = [
        USER,
        {"role": "assistant", "content": [block.model_dump() for block in first.content]},  # pyright: ignore[reportAssignmentType]
        {"role": "user", "content": "result"},
    ]
    second = await fake.create(spec(history))
    assert second.stop_reason == "end_turn"
    assert second.usage.input_tokens == 1200
    assert second.usage.output_tokens == 80


async def test_the_same_conversation_gets_the_same_reply(fake: FakeModel) -> None:
    """No hidden counter: a restarted process carries on where the conversation is."""
    first = await fake.create(spec([USER]))
    again = await fake.create(spec([USER]))
    assert first == again


async def test_token_counts_are_estimated_when_not_scripted(fake: FakeModel) -> None:
    reply = await fake.create(spec([USER]))
    assert reply.usage.input_tokens == await fake.count_tokens(spec([USER]))
    assert reply.usage.output_tokens > 0


async def test_going_past_the_script_fails_loudly(fake: FakeModel) -> None:
    history: list[MessageParam] = [USER, {"role": "assistant", "content": "a"}] * 2
    with pytest.raises(FakeScriptExhausted, match="2 replies; turn 2"):
        await fake.create(spec([*history, USER]))
    with pytest.raises(FakeScriptExhausted, match="'triage' script has 0 replies"):
        await fake.create(spec([USER], stage="triage"))


async def test_a_fake_can_be_built_in_code() -> None:
    fake = FakeModel(
        "claude-opus-5-5",
        {"triage": [FakeReply(content=({"type": "text", "text": "{}"},), usage=FakeUsage())]},
    )
    reply = await fake.create(spec([USER], stage="triage"))
    assert reply.content[0].type == "text"
    assert fake.calls[0].stage == "triage"


def test_settings_select_the_fake_or_the_real_client(tmp_path: Path) -> None:
    path = tmp_path / "script.yml"
    path.write_text(SCRIPT)
    client, model = make_client(Settings(model=f"fake:{path}"))
    assert isinstance(client, FakeModel)
    assert model == "claude-opus-5-5"

    client, model = make_client(Settings(model="anthropic:claude-sonnet-5-5"))
    assert client.provider == "anthropic"
    assert model == "claude-sonnet-5-5"

    with pytest.raises(ValueError, match="anthropic:<model id> or fake:<path>"):
        make_client(Settings(model="claude-opus-5-5"))
