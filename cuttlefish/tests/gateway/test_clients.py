"""`AnthropicClient` turns a `ModelRequest` into the SDK's arguments: effort inside
`output_config`, and the cache breakpoint for the conversation. A stub stands in for the
SDK, so nothing reaches the real API."""

from types import SimpleNamespace
from typing import Any, cast

from anthropic import AsyncAnthropic, omit
from anthropic.types import Message

from cuttlefish.gateway import AnthropicClient, ModelCallSpec, ModelRequest

MODEL = "claude-opus-5-5"
MESSAGE = Message.model_validate(
    {
        "id": "msg_stub",
        "type": "message",
        "role": "assistant",
        "model": MODEL,
        "content": [{"type": "text", "text": "ok"}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
)


class StubMessages:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.counted: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Message:
        self.created.append(kwargs)
        return MESSAGE

    async def count_tokens(self, **kwargs: Any) -> SimpleNamespace:
        self.counted.append(kwargs)
        return SimpleNamespace(input_tokens=7)


def client() -> tuple[AnthropicClient, StubMessages]:
    messages = StubMessages()
    sdk = cast(AsyncAnthropic, SimpleNamespace(messages=messages))
    return AnthropicClient(sdk), messages


def spec(request: ModelRequest) -> ModelCallSpec:
    return ModelCallSpec(model=MODEL, stage="implement", max_tokens=100, request=request)


async def test_effort_and_the_cache_reach_both_calls() -> None:
    anthropic, sdk = client()
    request = ModelRequest(messages=[{"role": "user", "content": "hi"}], effort="high", cache=True)

    assert await anthropic.count_tokens(spec(request)) == 7
    await anthropic.create(spec(request))

    for sent in (*sdk.counted, *sdk.created):
        assert sent["output_config"] == {"effort": "high"}
        assert sent["cache_control"] == {"type": "ephemeral"}
    [created] = sdk.created
    assert created["max_tokens"] == 100
    assert "thinking" not in created  # the model's own adaptive thinking


async def test_effort_is_merged_with_structured_output() -> None:
    anthropic, sdk = client()
    schema = {"type": "json_schema", "schema": {"type": "object"}}
    request = ModelRequest(
        messages=[{"role": "user", "content": "hi"}],
        output_config={"format": schema},  # pyright: ignore[reportArgumentType]
        effort="low",
    )
    await anthropic.create(spec(request))
    assert sdk.created[0]["output_config"] == {"format": schema, "effort": "low"}
    assert request.output_config == {"format": schema}  # the request isn't changed


async def test_nothing_is_sent_for_options_left_unset() -> None:
    anthropic, sdk = client()
    await anthropic.create(spec(ModelRequest(messages=[{"role": "user", "content": "hi"}])))
    [created] = sdk.created
    assert created["output_config"] is omit
    assert created["cache_control"] is omit
    assert created["system"] is omit
