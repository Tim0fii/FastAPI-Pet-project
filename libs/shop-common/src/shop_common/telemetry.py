"""OpenTelemetry tracing (OTLP -> Jaeger locally, -> ADOT collector -> X-Ray in AWS)
and Prometheus metrics."""

from __future__ import annotations

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy.ext.asyncio import AsyncEngine

from shop_common.config import BaseServiceSettings

_EXCLUDED = "health,ready,metrics"


def setup_tracing(settings: BaseServiceSettings) -> TracerProvider | None:
    if not settings.otel_enabled:
        return None
    provider = TracerProvider(
        resource=Resource.create(
            {
                "service.name": settings.service_name,
                "deployment.environment": settings.environment,
            }
        )
    )
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint, insecure=True)
        )
    )
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument()
    return provider


def instrument_app(app: FastAPI, settings: BaseServiceSettings) -> None:
    if settings.otel_enabled:
        FastAPIInstrumentor.instrument_app(app, excluded_urls=_EXCLUDED)
    if settings.metrics_enabled:
        Instrumentator(excluded_handlers=["/health", "/ready", "/metrics"]).instrument(app).expose(
            app, include_in_schema=False
        )


def instrument_engine(engine: AsyncEngine, settings: BaseServiceSettings) -> None:
    if settings.otel_enabled:
        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine)
