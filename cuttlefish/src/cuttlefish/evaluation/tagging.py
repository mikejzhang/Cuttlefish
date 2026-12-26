"""Tagging every span of an evaluation run with its run, bug and repeat (interface D).

    provider = setup_tracing("cuttlefish-eval")
    provider.add_span_processor(EvalTagger())
    with eval_tags(run_id, bug_id, repeat):
        await run_worker(...)        # every span started inside carries the tags

The tags live in a context variable, so tasks started inside the block (the worker's
loops) inherit them, and a slow or expensive eval ticket can be found in Jaeger.
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor

RUN_ID = "cuttlefish.eval.run_id"
BUG_ID = "cuttlefish.eval.bug_id"
REPEAT = "cuttlefish.eval.repeat"


@dataclass(frozen=True)
class EvalTags:
    run_id: str
    bug_id: str
    repeat: int


_current: ContextVar[EvalTags | None] = ContextVar("cuttlefish_eval_tags", default=None)


@contextmanager
def eval_tags(run_id: str, bug_id: str, repeat: int) -> Generator[EvalTags]:
    tags = EvalTags(run_id, bug_id, repeat)
    token = _current.set(tags)
    try:
        yield tags
    finally:
        _current.reset(token)


class EvalTagger(SpanProcessor):
    """Adds the current eval tags to every span as it starts."""

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        tags = _current.get()
        if tags is not None:
            span.set_attributes({RUN_ID: tags.run_id, BUG_ID: tags.bug_id, REPEAT: tags.repeat})

    def on_end(self, span: ReadableSpan) -> None:
        pass
