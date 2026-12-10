"""The optional exporter sends OTLP spans with operational metadata only."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from queue import Queue
from threading import Thread

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from sdlc_graph.telemetry import configure_tracing, tracer


def test_langfuse_otlp_contract(monkeypatch):
    received = Queue()

    class Capture(BaseHTTPRequestHandler):
        def do_POST(self):
            request = ExportTraceServiceRequest.FromString(
                self.rfile.read(int(self.headers["Content-Length"]))
            )
            received.put((self.path, self.headers, request))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args):
            pass

    with HTTPServer(("127.0.0.1", 0), Capture) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
        monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)
        monkeypatch.setenv(
            "LANGFUSE_BASE_URL", f"http://127.0.0.1:{server.server_port}"
        )
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "example-public")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "example-secret")
        provider = configure_tracing()
        try:
            with tracer.start_as_current_span(
                "workflow.node", attributes={"workflow.node.id": "test"}
            ):
                pass
            assert provider.force_flush()
            path, headers, request = received.get(timeout=3)
            assert path == "/api/public/otel/v1/traces"
            assert headers["Authorization"].startswith("Basic ")
            assert headers["x-langfuse-ingestion-version"] == "4"
            [span] = request.resource_spans[0].scope_spans[0].spans
            assert span.name == "workflow.node"
            assert {attribute.key for attribute in span.attributes} == {
                "workflow.node.id"
            }
        finally:
            provider.shutdown()
            server.shutdown()
            worker.join()


def test_partial_langfuse_configuration_is_rejected(monkeypatch):
    monkeypatch.delenv("LANGFUSE_BASE_URL", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "example-public")
    with pytest.raises(ValueError, match="together"):
        configure_tracing()
