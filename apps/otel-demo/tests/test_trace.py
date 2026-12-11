import json
import re

from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from otel_demo import main


def test_success_emits_five_related_spans_and_json(capsys):
    exporter = InMemorySpanExporter()
    assert main.emit_trace(exporter) == 0
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert list(result) == ["trace_id"]
    assert re.fullmatch(r"[0-9a-f]{32}", result["trace_id"])
    assert output.err == ""
    spans = exporter.get_finished_spans()
    assert len(spans) == 5
    assert {f"{span.context.trace_id:032x}" for span in spans} == {result["trace_id"]}
    root = next(span for span in spans if span.name == "otel-demo.run")
    generation = next(span for span in spans if span.name == "chat synthetic")
    assert root.parent is None
    assert generation.parent.span_id == root.context.span_id
    assert generation.attributes["langfuse.observation.type"] == "generation"
    assert generation.attributes["demo.synthetic"] is True
    assert generation.attributes["gen_ai.usage.input_tokens"] == 12
    assert all(span.attributes["langfuse.trace.name"] == "otel-demo" for span in spans)
    assert len({span.attributes["langfuse.session.id"] for span in spans}) == 1


class FailedExporter(SpanExporter):
    def export(self, spans):
        return SpanExportResult.FAILURE

    def shutdown(self):
        pass


def test_export_failure_returns_nonzero(capsys):
    assert main.emit_trace(FailedExporter()) == 1
    output = capsys.readouterr()
    assert re.fullmatch(r"[0-9a-f]{32}", json.loads(output.out)["trace_id"])
    assert "export failed" in output.err


def test_endpoint_is_a_base_url(monkeypatch):
    seen = []
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318/")
    monkeypatch.setattr(main, "OTLPSpanExporter", lambda endpoint: seen.append(endpoint))
    monkeypatch.setattr(main, "emit_trace", lambda exporter: 0)
    assert main.main() == 0
    assert seen == ["http://collector:4318/v1/traces"]


def test_spans_carry_the_documented_attributes(monkeypatch):
    monkeypatch.setenv("POD_NAME", "otel-demo-abc12")
    exporter = InMemorySpanExporter()
    assert main.emit_trace(exporter) == 0
    spans = {span.name: span for span in exporter.get_finished_spans()}
    assert sorted(spans) == ["chat synthetic", "otel-demo.assess", "otel-demo.generate", "otel-demo.prepare", "otel-demo.run"]
    assert spans["otel-demo.prepare"].attributes["demo.synthetic"] is True
    assert spans["otel-demo.generate"].attributes["demo.synthetic"] is True
    assert spans["otel-demo.generate"].parent.span_id == spans["chat synthetic"].context.span_id
    assert spans["otel-demo.assess"].attributes["demo.assessment.passed"] is True
    assert spans["otel-demo.run"].attributes["langfuse.observation.output"] == main.OUTPUT
    # One run is one session, named after the pod when there is one.
    for span in spans.values():
        assert span.attributes["langfuse.session.id"] == span.attributes["session.id"] == "otel-demo-abc12"
        assert span.attributes["langfuse.release"] == main.VERSION


def test_session_is_random_without_a_pod_name(monkeypatch):
    monkeypatch.delenv("POD_NAME", raising=False)
    first, second = main.trace_attributes(), main.trace_attributes()
    assert re.fullmatch(r"[0-9a-f]{32}", first["session.id"])
    assert first["langfuse.session.id"] == first["session.id"] != second["session.id"]
    monkeypatch.setenv("POD_NAME", "")
    assert re.fullmatch(r"[0-9a-f]{32}", main.trace_attributes()["session.id"])


class RaisingExporter(FailedExporter):
    def export(self, spans):
        raise ConnectionError("collector is down")


def test_recording_exporter_remembers_what_happened():
    for inner, failed in ((InMemorySpanExporter(), False), (FailedExporter(), True)):
        recording = main.RecordingExporter(inner)
        assert (recording.exported, recording.failed) == (False, False)
        recording.export([])
        assert (recording.exported, recording.failed) == (True, failed)
    recording = main.RecordingExporter(RaisingExporter())
    try:
        recording.export([])
    except ConnectionError:
        pass
    else:
        raise AssertionError("the exporter's exception was swallowed")
    assert (recording.exported, recording.failed) == (True, True)


def test_an_exporter_that_raises_is_a_failure(capsys):
    assert main.emit_trace(RaisingExporter()) == 1
    assert "export failed" in capsys.readouterr().err


def test_a_flush_that_does_not_finish_is_a_failure(monkeypatch, capsys):
    class NeverFlushed(main.TracerProvider):
        def force_flush(self, *args, **kwargs):
            super().force_flush(*args, **kwargs)
            return False

    monkeypatch.setattr(main, "TracerProvider", NeverFlushed)
    assert main.emit_trace(InMemorySpanExporter()) == 1
    assert "export failed" in capsys.readouterr().err


def test_nothing_exported_is_a_failure(monkeypatch, capsys):
    # A processor that drops every span: the flush succeeds and no export fails, but nothing was sent.
    class Dropping(main.SpanProcessor):
        def __init__(self, exporter):
            pass

    monkeypatch.setattr(main, "BatchSpanProcessor", Dropping)
    assert main.emit_trace(InMemorySpanExporter()) == 1
    assert "export failed" in capsys.readouterr().err


def test_main_reports_a_setup_failure(monkeypatch, capsys):
    def refuse(endpoint):
        raise ValueError("bad endpoint")

    monkeypatch.setattr(main, "OTLPSpanExporter", refuse)
    assert main.main() == 1
    assert "bad endpoint" in capsys.readouterr().err


def test_default_endpoint_is_the_collector_service(monkeypatch):
    seen = []
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.setattr(main, "OTLPSpanExporter", lambda endpoint: seen.append(endpoint))
    monkeypatch.setattr(main, "emit_trace", lambda exporter: 0)
    assert main.main() == 0
    assert seen == ["http://otel-collector.observability.svc:4318/v1/traces"]
