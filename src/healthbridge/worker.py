from __future__ import annotations

import asyncio
import time
from typing import Literal, NamedTuple

from aiokafka import AIOKafkaConsumer
from beanie import init_beanie
from motor.motor_asyncio import AsyncIOMotorClient
from opentelemetry import trace
from opentelemetry.context import attach, detach
from opentelemetry.propagate import extract

from healthbridge.config import get_settings
from healthbridge.ingestion.events import RawFhirEvent
from healthbridge.ingestion.kafka import EventPublisher, KafkaPublisher
from healthbridge.models import (
    DocumentReferenceDocument,
    ImmunizationDocument,
    ObservationDocument,
    PatientDocument,
    ProcessedEvent,
    normalize_resource,
)
from healthbridge.observability.metrics import (
    pipeline_latency_seconds,
    resources_ingested_total,
    validation_failures_total,
)
from healthbridge.observability.tracing import configure_tracing_provider
from healthbridge.services.repository import upsert_resource


async def process_event(event: RawFhirEvent) -> bool:
    """Normalize one raw event once; a changed resource gets a new payload digest."""

    tracer = trace.get_tracer("healthbridge.worker")
    with tracer.start_as_current_span("fhir.normalize_and_store") as span:
        span.set_attribute("healthbridge.event_id", event.event_id)
        span.set_attribute("healthbridge.source", event.source)
        if await ProcessedEvent.find_one(ProcessedEvent.digest == event.digest):
            span.set_attribute("healthbridge.duplicate", True)
            return False
        started = time.perf_counter()
        try:
            resource = normalize_resource(event.resource, source=event.source)
            await upsert_resource(resource)
            await ProcessedEvent(digest=event.digest).insert()
        except Exception:
            validation_failures_total.labels(source=event.source).inc()
            raise
        resources_ingested_total.labels(
            resource_type=resource.raw["resourceType"], source=event.source
        ).inc()
        pipeline_latency_seconds.labels(source=event.source).observe(time.perf_counter() - started)
        return True


class DeliveryResult(NamedTuple):
    outcome: Literal["stored", "duplicate", "dead-letter"]
    attempts: int


async def handle_delivery(event: RawFhirEvent, publisher: EventPublisher) -> DeliveryResult:
    """Resolve a delivery before the consumer commits its offset."""

    attempt = 1
    while True:
        try:
            written = await process_event(event)
        except Exception as exc:
            if attempt == 3:
                # A failed dead-letter send must propagate back to the consumer.
                await publisher.publish_dead_letter(event, str(exc))
                return DeliveryResult("dead-letter", attempt)
            await asyncio.sleep(0.25 * 2 ** (attempt - 1))
            attempt += 1
        else:
            return DeliveryResult("stored" if written else "duplicate", attempt)


async def main() -> None:
    settings = get_settings()
    configure_tracing_provider(settings)
    mongo = AsyncIOMotorClient(settings.mongo_uri)
    await init_beanie(
        database=mongo[settings.mongo_database],
        document_models=[
            PatientDocument,
            ObservationDocument,
            ImmunizationDocument,
            DocumentReferenceDocument,
            ProcessedEvent,
        ],
    )
    publisher = KafkaPublisher(settings)
    consumer = AIOKafkaConsumer(
        settings.kafka_raw_topic,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=settings.kafka_consumer_group,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    await publisher.start()
    await consumer.start()
    try:
        async for message in consumer:
            event = RawFhirEvent.model_validate_json(message.value)
            carrier = {name: value.decode() for name, value in message.headers}
            context_token = attach(extract(carrier))
            try:
                await handle_delivery(event, publisher)
                await consumer.commit()
            finally:
                detach(context_token)
    finally:
        await consumer.stop()
        await publisher.stop()
        mongo.close()


if __name__ == "__main__":
    asyncio.run(main())
