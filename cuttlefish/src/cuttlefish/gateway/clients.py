"""Model clients: the Claude API through the Anthropic SDK, or a scripted fake.

Only the gateway uses these (ARCHITECTURE.md section 5). Requests and responses use
the SDK's own types, Anthropic's native message format (ADR-0005), whichever client
is behind them.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from anthropic import AsyncAnthropic, Omit, omit
from anthropic.types import (
    CacheControlEphemeralParam,
    Message,
    MessageParam,
    OutputConfigParam,
    TextBlockParam,
    ToolParam,
)

from cuttlefish.config import Settings

__all__ = [
    "AnthropicClient",
    "Effort",
    "ModelCallSpec",
    "ModelClient",
    "ModelRequest",
    "make_client",
]

type Effort = Literal["low", "medium", "high", "xhigh", "max"]


@dataclass(frozen=True)
class ModelRequest:
    """What a caller asks the model. The gateway adds the model and the output limit.

    Thinking isn't set: current models think adaptively by default, and Opus 5.5 can't
    turn it off. Thinking tokens are output tokens, so `max_tokens` caps them and the
    budget check's worst case already includes them. `effort` is how hard the model
    thinks and works, the main trade between quality and cost.
    """

    messages: Sequence[MessageParam]
    system: str | Sequence[TextBlockParam] | None = None
    tools: Sequence[ToolParam] = ()
    # Structured output, for single-answer calls such as triage.
    output_config: OutputConfigParam | None = None
    # Lower than the configured maximum, for calls that need little output.
    max_tokens: int | None = None
    # Sent as `output_config.effort`; None leaves the model's default.
    effort: Effort | None = None
    # Cache the conversation up to its last message, so each turn of a loop reads the
    # turns before it from the cache. Breakpoints marked in `system` are kept as well.
    cache: bool = False


@dataclass(frozen=True)
class ModelCallSpec:
    """One call as the gateway sends it to a client."""

    model: str
    stage: str  # triage, specify, implement; lets a fake model follow a script per stage
    max_tokens: int
    request: ModelRequest


class ModelClient(Protocol):
    @property
    def provider(self) -> str:
        """The `gen_ai.provider.name` for spans, for example "anthropic"."""
        ...

    async def count_tokens(self, call: ModelCallSpec) -> int:
        """The input tokens the call would send."""
        ...

    async def create(self, call: ModelCallSpec) -> Message: ...


class AnthropicClient:
    """The Claude API. The SDK retries connection errors, 429 and 5xx itself."""

    provider = "anthropic"

    def __init__(self, sdk: AsyncAnthropic) -> None:
        self._sdk = sdk

    async def count_tokens(self, call: ModelCallSpec) -> int:
        request = call.request
        counted = await self._sdk.messages.count_tokens(
            model=call.model,
            messages=request.messages,
            system=_system(request.system),
            tools=request.tools or omit,
            output_config=_output_config(request),
            cache_control=_cache_control(request),
        )
        return counted.input_tokens

    async def create(self, call: ModelCallSpec) -> Message:
        request = call.request
        return await self._sdk.messages.create(
            model=call.model,
            max_tokens=call.max_tokens,
            messages=request.messages,
            system=_system(request.system),
            tools=request.tools or omit,
            output_config=_output_config(request),
            cache_control=_cache_control(request),
        )


def _output_config(request: ModelRequest) -> OutputConfigParam | Omit:
    config: OutputConfigParam = {**(request.output_config or {})}
    if request.effort is not None:
        config["effort"] = request.effort
    return config or omit


def _cache_control(request: ModelRequest) -> CacheControlEphemeralParam | Omit:
    return {"type": "ephemeral"} if request.cache else omit


def _system(system: str | Sequence[TextBlockParam] | None) -> str | list[TextBlockParam] | Omit:
    if system is None:
        return omit  # the SDK's "leave it out"
    return system if isinstance(system, str) else list(system)


def make_client(settings: Settings) -> tuple[ModelClient, str]:
    """The client and model named by `settings.model`, `anthropic:<id>` or `fake:<path>`."""
    kind, _, target = settings.model.partition(":")
    if kind == "anthropic" and target:
        key = settings.anthropic_api_key
        sdk = AsyncAnthropic(api_key=key.get_secret_value() if key else None)
        return AnthropicClient(sdk), target
    if kind == "fake" and target:
        from cuttlefish.gateway.fake import FakeModel

        fake = FakeModel.from_file(Path(target))
        return fake, fake.model
    raise ValueError(f"CUTTLEFISH_MODEL must be anthropic:<model id> or fake:<path>, not {kind!r}")
