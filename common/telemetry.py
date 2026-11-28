import logging

from opentelemetry import trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from temporalio.contrib.opentelemetry import TracingInterceptor
from temporalio.runtime import PrometheusConfig, Runtime, TelemetryConfig

from common.config import settings

_configured = False
_runtime: Runtime | None = None


def setup_tracing() -> None:
    global _configured
    if _configured or not settings.otel_endpoint:
        return
    resource = Resource.create({"service.name": settings.service_name})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_endpoint, insecure=True)))
    trace.set_tracer_provider(provider)
    setup_log_export(resource)
    HTTPXClientInstrumentor().instrument()
    _configured = True


def setup_log_export(resource: Resource) -> None:
    """Send Python log records (INFO and up) to the same OTLP endpoint, tagged with the active trace."""
    logs = LoggerProvider(resource=resource)
    logs.add_log_record_processor(
        BatchLogRecordProcessor(OTLPLogExporter(endpoint=settings.otel_endpoint, insecure=True))
    )
    set_logger_provider(logs)
    root = logging.getLogger()
    handler = LoggingHandler(level=logging.INFO, logger_provider=logs)
    # httpx logs every request at INFO; those are already spans, so only its warnings are exported.
    handler.addFilter(
        lambda record: record.levelno >= logging.WARNING or not record.name.startswith(("httpx", "httpcore"))
    )
    root.addHandler(handler)
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)


def temporal_interceptors() -> list[TracingInterceptor]:
    return [TracingInterceptor()] if settings.otel_endpoint else []


def temporal_runtime() -> Runtime | None:
    global _runtime
    if _runtime is None and settings.temporal_metrics_port:
        _runtime = Runtime(
            telemetry=TelemetryConfig(
                metrics=PrometheusConfig(bind_address=f"0.0.0.0:{settings.temporal_metrics_port}")
            )
        )
    return _runtime
