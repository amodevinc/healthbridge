from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import structlog
from beanie import init_beanie
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from prometheus_fastapi_instrumentator import Instrumentator

from healthbridge.api.demo import router as demo_router
from healthbridge.api.ingestion import router as ingestion_router
from healthbridge.api.routes import router
from healthbridge.api.status import router as status_router
from healthbridge.config import Settings, get_settings
from healthbridge.ingestion.kafka import KafkaPublisher, NullPublisher
from healthbridge.ingestion.smart_card import SmartCardVerifier
from healthbridge.models import (
    DocumentReferenceDocument,
    ImmunizationDocument,
    ObservationDocument,
    PatientDocument,
    ProcessedEvent,
    ProcessedMail,
)
from healthbridge.observability.tracing import configure_tracing
from healthbridge.services.auth import JwtValidator

logger = structlog.get_logger()
MongoClientFactory = Callable[[str], Any]


def create_app(
    settings: Settings | None = None,
    mongo_client_factory: MongoClientFactory = AsyncIOMotorClient,
) -> FastAPI:
    """Create an independently testable FastAPI application."""

    runtime_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        client = mongo_client_factory(runtime_settings.mongo_uri)
        await init_beanie(
            database=client[runtime_settings.mongo_database],
            document_models=[
                PatientDocument,
                ObservationDocument,
                ImmunizationDocument,
                DocumentReferenceDocument,
                ProcessedEvent,
                ProcessedMail,
            ],
        )
        publisher = (
            KafkaPublisher(runtime_settings) if runtime_settings.kafka_enabled else NullPublisher()
        )
        await publisher.start()
        app.state.mongo_client = client
        app.state.settings = runtime_settings
        app.state.jwt_validator = JwtValidator(runtime_settings)
        app.state.publisher = publisher
        app.state.smart_card_verifier = SmartCardVerifier()
        logger.info("application_started", database=runtime_settings.mongo_database)
        try:
            yield
        finally:
            await publisher.stop()
            client.close()
            logger.info("application_stopped")

    app = FastAPI(
        title="Healthbridge",
        version="0.1.0",
        description="Synthetic-data async FHIR R4 ingestion API.",
        lifespan=lifespan,
    )
    app.include_router(router)
    app.include_router(ingestion_router)
    app.include_router(status_router)
    app.include_router(demo_router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            origin.strip()
            for origin in runtime_settings.dashboard_allowed_origins.split(",")
            if origin.strip()
        ],
        allow_methods=["GET", "POST"],
        allow_headers=["X-Healthbridge-Demo-Key"],
    )

    @app.get("/healthz", tags=["operations"])
    async def healthcheck() -> dict[str, str]:
        return {"status": "ok"}

    Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)
    configure_tracing(app, runtime_settings)
    return app


app = create_app()
