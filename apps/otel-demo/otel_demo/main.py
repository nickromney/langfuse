"""Emit a synthetic, Langfuse-compatible trace over OTLP/HTTP."""

import json
import os
import sys
import uuid

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult

VERSION = "0.2.0"
PROMPT = "demo diagnostic model ping"
OUTPUT = "Synthetic response; no model API was called."
DEFAULT_ENDPOINT = "http://otel-collector.observability.svc:4318"


class TraceContextProcessor(SpanProcessor):
    """Add Langfuse trace fields to every observation."""

    def __init__(self, attributes):
        self.attributes = attributes

    def on_start(self, span, parent_context=None):
        span.set_attributes(self.attributes)


class RecordingExporter(SpanExporter):
    """Remember any failed batch, including exceptions raised by an exporter."""

    def __init__(self, exporter):
        self.exporter = exporter
        self.exported = False
        self.failed = False

    def export(self, spans):
        self.exported = True
        try:
            result = self.exporter.export(spans)
        except Exception:
            self.failed = True
            raise
        if result != SpanExportResult.SUCCESS:
            self.failed = True
        return result

    def shutdown(self):
        self.exporter.shutdown()

    def force_flush(self, timeout_millis=30000):
        return self.exporter.force_flush(timeout_millis)


def trace_attributes():
    run_id = os.environ.get("POD_NAME") or uuid.uuid4().hex
    return {
        "langfuse.trace.name": "otel-demo",
        "langfuse.session.id": run_id,
        "session.id": run_id,
        "langfuse.user.id": "otel-demo",
        "langfuse.trace.tags": ["otel-demo", "synthetic", "diagnostic"],
        "langfuse.release": VERSION,
    }


def traced_run(tracer):
    """Create one trace with five spans and return its trace ID."""
    with tracer.start_as_current_span("otel-demo.run", attributes={"langfuse.observation.input": PROMPT}) as root:
        trace_id = f"{root.get_span_context().trace_id:032x}"
        with tracer.start_as_current_span("otel-demo.prepare", attributes={"demo.synthetic": True}):
            pass
        with tracer.start_as_current_span("chat synthetic", attributes={
            "langfuse.observation.type": "generation",
            "gen_ai.system": "synthetic",
            "gen_ai.provider.name": "synthetic",
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": "synthetic",
            "langfuse.observation.input": PROMPT,
            "demo.synthetic": True,
            "gen_ai.usage.input_tokens": 12,
            "gen_ai.usage.output_tokens": 3,
            "langfuse.observation.output": OUTPUT,
        }):
            with tracer.start_as_current_span("otel-demo.generate", attributes={"demo.synthetic": True}):
                pass
        with tracer.start_as_current_span("otel-demo.assess", attributes={
            "demo.assessment.passed": True,
            "langfuse.observation.output": "usable answer",
        }):
            pass
        root.set_attribute("langfuse.observation.output", OUTPUT)
    return trace_id


def emit_trace(exporter):
    recording = RecordingExporter(exporter)
    provider = TracerProvider(resource=Resource.create({
        "service.name": os.environ.get("OTEL_SERVICE_NAME", "otel-demo"),
        "service.namespace": "demo",
        "service.version": VERSION,
    }))
    provider.add_span_processor(TraceContextProcessor(trace_attributes()))
    provider.add_span_processor(BatchSpanProcessor(recording))
    try:
        trace_id = traced_run(provider.get_tracer("demo.otel_demo", VERSION))
        flushed = provider.force_flush()
    finally:
        provider.shutdown()
    print(json.dumps({"trace_id": trace_id}), flush=True)
    if not flushed or not recording.exported or recording.failed:
        print("OTLP span export failed", file=sys.stderr)
        return 1
    return 0


def main():
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", DEFAULT_ENDPOINT).rstrip("/")
    try:
        return emit_trace(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces"))
    except Exception as error:
        print(f"OTLP trace generation or export failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
