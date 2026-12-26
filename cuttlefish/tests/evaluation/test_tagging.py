"""Every span started inside an eval run carries its run, bug and repeat (interface D)."""

import asyncio

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from cuttlefish.evaluation.tagging import BUG_ID, REPEAT, RUN_ID, EvalTagger, eval_tags


async def test_spans_inside_a_run_are_tagged_even_in_tasks_it_starts() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(EvalTagger())
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")

    async def worker_step() -> None:
        with tracer.start_as_current_span("model call"):
            await asyncio.sleep(0)

    with tracer.start_as_current_span("before"):
        pass
    with eval_tags("run-1", "status-says-okay", 2):
        await asyncio.create_task(worker_step())
    with tracer.start_as_current_span("after"):
        pass

    spans = {span.name: dict(span.attributes or {}) for span in exporter.get_finished_spans()}
    assert spans["model call"] == {RUN_ID: "run-1", BUG_ID: "status-says-okay", REPEAT: 2}
    assert RUN_ID not in spans["before"]
    assert RUN_ID not in spans["after"]
