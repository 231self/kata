"""Export operational traces without sending source, prompts or artifact contents."""

import os
from base64 import b64encode

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
from opentelemetry.trace import ProxyTracerProvider

# This application-scoped provider can be initialized again in an isolated test lifespan.
_provider = ProxyTracerProvider()


class _ApplicationTracer:
    def start_as_current_span(self, name: str, *args, **kwargs):
        return _provider.get_tracer("sdlc_graph").start_as_current_span(
            name, *args, **kwargs
        )


tracer = _ApplicationTracer()


def configure_tracing() -> TracerProvider:
    global _provider
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    host = os.getenv("LANGFUSE_BASE_URL")
    if any((public_key, secret_key, host)) and not all((public_key, secret_key, host)):
        raise ValueError(
            "Set LANGFUSE_BASE_URL, LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY together"
        )

    provider = TracerProvider(
        resource=Resource.create({"service.name": "sdlc-graph-lab"}),
        shutdown_on_exit=False,
    )
    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"
    ):
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    if os.getenv("SDLC_TRACE_CONSOLE") == "1":
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    if public_key and secret_key and host:
        auth = b64encode(f"{public_key}:{secret_key}".encode()).decode()
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(
                    endpoint=f"{host.rstrip('/')}/api/public/otel/v1/traces",
                    headers={
                        "Authorization": f"Basic {auth}",
                        "x-langfuse-ingestion-version": "4",
                    },
                )
            )
        )
    _provider = provider
    return provider
