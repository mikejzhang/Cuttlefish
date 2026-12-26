"""A scripted fake model, so the gateway, harness, graphs and worker can be tested
without calling the real API (ARCHITECTURE.md section 13).

A script lists the replies for each stage, in order. The reply for a call is chosen by
how many assistant turns the conversation already has, not by a counter, so the fake
keeps no state between calls: a worker that is killed and restarted carries on at the
right reply, just as a real model would see the same conversation again.

    model: claude-opus-5-5          # priced as this model
    stages:
      specify:
        - content:
            - {type: text, text: "I'll read the page first."}
            - {type: tool_use, name: read_file, input: {path: src/app/page.tsx}}
        - content:
            - {type: tool_use, name: finish, input: {summary: Test written}}
          usage: {input_tokens: 1200, output_tokens: 80}   # optional
          delay_s: 0.5                                     # optional, for timing tests

Token counts default to an estimate from the text's length. Tool-use IDs default to
`toolu_<stage>_<turn>_<index>`. The stop reason is `tool_use` when the reply calls a
tool and `end_turn` otherwise, unless the script says (with `stop_details` for a
refusal). Each call's request, effort and cache flag included, is kept in `calls`.
"""

import asyncio
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import yaml
from anthropic.types import Message
from pydantic import BaseModel, ConfigDict, Field

from cuttlefish.gateway.clients import ModelCallSpec

__all__ = ["FakeModel", "FakeReply", "FakeScriptExhausted", "FakeUsage"]

type StopReason = Literal[
    "end_turn",
    "max_tokens",
    "stop_sequence",
    "tool_use",
    "refusal",
    "model_context_window_exceeded",
]


class FakeUsage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


class FakeReply(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    content: tuple[dict[str, Any], ...] = Field(min_length=1)
    stop_reason: StopReason | None = None
    # For a refusal: {type: refusal, category: cyber, explanation: ...}
    stop_details: dict[str, Any] | None = None
    usage: FakeUsage = FakeUsage()
    delay_s: float = 0


class FakeScript(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    stages: dict[str, tuple[FakeReply, ...]]


class FakeScriptExhausted(Exception):  # noqa: N818  (reads better at the raise site)
    """The conversation has gone past the end of the stage's script."""


class FakeModel:
    provider = "fake"

    def __init__(self, model: str, stages: Mapping[str, Sequence[FakeReply]]) -> None:
        self.model = model
        self.stages = {stage: tuple(replies) for stage, replies in stages.items()}
        self.calls: list[ModelCallSpec] = []  # every call made, for tests to inspect

    @classmethod
    def from_file(cls, path: Path) -> FakeModel:
        script = FakeScript.model_validate(yaml.safe_load(path.read_text()))
        return cls(script.model, script.stages)

    async def count_tokens(self, call: ModelCallSpec) -> int:
        request = call.request
        return _estimate_tokens([request.system, list(request.messages), list(request.tools)])

    async def create(self, call: ModelCallSpec) -> Message:
        self.calls.append(call)
        turn = sum(1 for message in call.request.messages if message["role"] == "assistant")
        replies = self.stages.get(call.stage, ())
        if turn >= len(replies):
            raise FakeScriptExhausted(
                f"The {call.stage!r} script has {len(replies)} replies; turn {turn} was asked for"
            )
        reply = replies[turn]
        if reply.delay_s:
            await asyncio.sleep(reply.delay_s)

        content = [
            {"id": f"toolu_{call.stage}_{turn}_{index}", **block}
            if block.get("type") == "tool_use"
            else block
            for index, block in enumerate(reply.content)
        ]
        calls_tool = any(block.get("type") == "tool_use" for block in content)
        usage = reply.usage
        return Message.model_validate(
            {
                "id": f"msg_fake_{call.stage}_{turn}",
                "type": "message",
                "role": "assistant",
                "model": call.model,
                "content": content,
                "stop_reason": reply.stop_reason or ("tool_use" if calls_tool else "end_turn"),
                "stop_sequence": None,
                "stop_details": reply.stop_details,
                "usage": {
                    "input_tokens": usage.input_tokens
                    if usage.input_tokens is not None
                    else await self.count_tokens(call),
                    "output_tokens": usage.output_tokens
                    if usage.output_tokens is not None
                    else _estimate_tokens(content),
                    "cache_read_input_tokens": usage.cache_read_input_tokens,
                    "cache_creation_input_tokens": usage.cache_creation_input_tokens,
                },
            }
        )


def _estimate_tokens(value: object) -> int:
    """About four characters a token: enough for fake costs to be realistic."""
    return max(1, math.ceil(len(json.dumps(value, default=str)) / 4))
