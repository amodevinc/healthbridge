from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from healthbridge.config import Settings


def configure_tracing_provider(settings: Settings) -> bool:
    """Configure one process-local trace provider and report whether it is active."""

    if not settings.otel_enabled:
        return False
    provider = TracerProvider(resource=Resource.create({SERVICE_NAME: settings.app_name}))
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint, insecure=True)
        )
    )
    trace.set_tracer_provider(provider)
    return True


def configure_tracing(app: FastAPI, settings: Settings) -> None:
    """Wire FastAPI spans to the collector when telemetry is enabled."""

    if not configure_tracing_provider(settings):
        return
    FastAPIInstrumentor.instrument_app(app)
