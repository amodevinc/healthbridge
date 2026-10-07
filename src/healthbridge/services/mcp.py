from __future__ import annotations

import asyncio
import base64
import hashlib
from collections.abc import Callable
from typing import Any

from beanie import init_beanie
from motor.motor_asyncio import AsyncIOMotorClient

from healthbridge.config import Settings
from healthbridge.ingestion.events import RawFhirEvent
from healthbridge.ingestion.kafka import EventPublisher, KafkaPublisher, NullPublisher
from healthbridge.models import (
    DocumentReferenceDocument,
    ImmunizationDocument,
    ObservationDocument,
    PatientDocument,
    ProcessedEvent,
    ProcessedMail,
)

MongoClientFactory = Callable[[str], Any]
PublisherFactory = Callable[[Settings], EventPublisher]


class HealthbridgeMcpService:
    """Data access and write boundary shared by the MCP tool definitions.

    The stdio MCP process is deliberately separate from FastAPI. It reads the
    same synthetic pipeline database and sends mutations through the raw Kafka
    topic, so an LLM cannot bypass FHIR validation or worker idempotency.
    """

    def __init__(
        self,
        settings: Settings,
        mongo_client_factory: MongoClientFactory = AsyncIOMotorClient,
        publisher_factory: PublisherFactory | None = None,
    ) -> None:
        self.settings = settings
        self._mongo_client_factory = mongo_client_factory
        self._publisher_factory = publisher_factory or (
            lambda runtime_settings: (
                KafkaPublisher(runtime_settings)
                if runtime_settings.kafka_enabled
                else NullPublisher()
            )
        )
        self._client: Any | None = None
        self._publisher: EventPublisher | None = None
        self._start_lock = asyncio.Lock()

    async def start(self) -> None:
        if self._client is not None:
            return
        async with self._start_lock:
            if self._client is not None:
                return
            client = self._mongo_client_factory(self.settings.mongo_uri)
            await init_beanie(
                database=client[self.settings.mongo_database],
                document_models=[
                    PatientDocument,
                    ObservationDocument,
                    ImmunizationDocument,
                    DocumentReferenceDocument,
                    ProcessedEvent,
                    ProcessedMail,
                ],
            )
            publisher = self._publisher_factory(self.settings)
            await publisher.start()
            self._client = client
            self._publisher = publisher

    async def close(self) -> None:
        if self._publisher is not None:
            await self._publisher.stop()
            self._publisher = None
        if self._client is not None:
            self._client.close()
            self._client = None

    async def find_patient(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Find synthetic patients by case-insensitive name or identifier."""

        await self.start()
        needle = query.strip().casefold()
        if not needle:
            raise ValueError("A patient name or identifier is required")
        if not 1 <= limit <= 50:
            raise ValueError("limit must be between 1 and 50")

        candidates = await PatientDocument.find_all().limit(250).to_list()
        matches: list[dict[str, Any]] = []
        for patient in candidates:
            searchable = " ".join(
                [patient.family_name or "", *patient.given_names, *patient.identifiers]
            ).casefold()
            if needle in searchable:
                matches.append(patient.raw)
            if len(matches) == limit:
                break
        return matches

    async def get_patient_timeline(self, patient_id: str, limit: int = 50) -> dict[str, Any]:
        """Return a synthetic patient plus their normalized events in time order."""

        await self.start()
        if not patient_id.strip():
            raise ValueError("A patient id is required")
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")

        patient = await PatientDocument.find_one(PatientDocument.fhir_id == patient_id)
        if patient is None:
            raise ValueError("FHIR Patient not found")

        timeline: list[dict[str, Any]] = []
        for resource_type, model in (
            ("Observation", ObservationDocument),
            ("Immunization", ImmunizationDocument),
            ("DocumentReference", DocumentReferenceDocument),
        ):
            records = (
                await model.find(model.patient_id == patient_id)
                .sort(-model.updated_at)
                .limit(limit)
                .to_list()
            )
            timeline.extend(
                {
                    "resource_type": resource_type,
                    "ingested_at": record.updated_at.isoformat(),
                    "resource": record.raw,
                }
                for record in records
            )
        timeline.sort(key=lambda item: item["ingested_at"], reverse=True)
        return {"patient": patient.raw, "timeline": timeline[:limit]}

    async def ingest_document(
        self,
        patient_id: str,
        title: str,
        content: str,
        document_type: str = "clinical-note",
        synthetic: bool = False,
    ) -> dict[str, str]:
        """Queue one explicitly synthetic text document as a FHIR DocumentReference."""

        await self.start()
        if not self.settings.mcp_write_enabled:
            raise ValueError("MCP document ingestion is disabled by configuration")
        if not self.settings.kafka_enabled:
            raise ValueError("MCP document ingestion requires the Kafka pipeline")
        if not synthetic:
            raise ValueError("Only explicitly marked synthetic documents are accepted")
        if not patient_id.strip() or not title.strip() or not content.strip():
            raise ValueError("patient_id, title, and content are required")
        if self._publisher is None:
            raise RuntimeError("MCP publisher did not start")

        digest = hashlib.sha256(
            f"{patient_id}\x00{title}\x00{document_type}\x00{content}".encode()
        ).hexdigest()
        resource = {
            "resourceType": "DocumentReference",
            "id": f"mcp-{digest[:32]}",
            "status": "current",
            "subject": {"reference": f"Patient/{patient_id}"},
            "type": {
                "coding": [
                    {
                        "system": "https://healthbridge.example/fhir/document-types",
                        "code": document_type,
                    }
                ]
            },
            "content": [
                {
                    "attachment": {
                        "contentType": "text/plain; charset=utf-8",
                        "title": title,
                        "data": base64.b64encode(content.encode()).decode(),
                    }
                }
            ],
        }
        event = RawFhirEvent(resource=resource, source="mcp")
        await self._publisher.publish_raw(event)
        return {"event_id": event.event_id, "status": "accepted"}
