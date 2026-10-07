from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from collections.abc import Callable
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from typing import Any

import httpx
import structlog
from beanie import init_beanie
from motor.motor_asyncio import AsyncIOMotorClient

from healthbridge.config import Settings, get_settings
from healthbridge.ingestion.events import RawFhirEvent
from healthbridge.ingestion.kafka import EventPublisher, KafkaPublisher, NullPublisher
from healthbridge.models import FHIR_MODEL_TYPES, ProcessedMail

logger = structlog.get_logger()
MongoClientFactory = Callable[[str], Any]
PublisherFactory = Callable[[Settings], EventPublisher]


def _message_identity(message: EmailMessage, raw: bytes) -> str:
    return str(message.get("Message-ID") or f"sha256:{hashlib.sha256(raw).hexdigest()}")


def _fhir_resources_from_json(payload: bytes) -> list[dict[str, Any]]:
    try:
        decoded = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    if not isinstance(decoded, dict):
        return []
    if decoded.get("resourceType") in FHIR_MODEL_TYPES:
        return [decoded]
    if decoded.get("resourceType") != "Bundle":
        return []
    return [
        entry["resource"]
        for entry in decoded.get("entry", [])
        if isinstance(entry, dict)
        and isinstance(entry.get("resource"), dict)
        and entry["resource"].get("resourceType") in FHIR_MODEL_TYPES
    ]


def resources_from_email(raw: bytes) -> tuple[str, list[dict[str, Any]]]:
    """Extract supported FHIR JSON attachments or preserve a generic attachment.

    The optional X-Healthbridge-Patient header associates a generic attachment
    with a FHIR Patient id. This connector is for synthetic demo email only.
    """

    message = BytesParser(policy=policy.default).parsebytes(raw)
    message_id = _message_identity(message, raw)
    patient_id = str(message.get("X-Healthbridge-Patient") or "").strip()
    resources: list[dict[str, Any]] = []
    attachment_index = 0
    for part in message.walk():
        filename = part.get_filename()
        if part.get_content_disposition() != "attachment" and not filename:
            continue
        payload = part.get_payload(decode=True) or b""
        content_type = part.get_content_type()
        if content_type in {"application/fhir+json", "application/json"}:
            parsed_resources = _fhir_resources_from_json(payload)
            if parsed_resources:
                resources.extend(parsed_resources)
                continue
        attachment_index += 1
        attachment_digest = hashlib.sha256(
            f"{message_id}\x00{attachment_index}".encode()
        ).hexdigest()
        resource: dict[str, Any] = {
            "resourceType": "DocumentReference",
            "id": f"smtp-{attachment_digest[:32]}",
            "status": "current",
            "type": {
                "coding": [
                    {
                        "system": "https://healthbridge.example/fhir/document-types",
                        "code": "email-attachment",
                    }
                ]
            },
            "content": [
                {
                    "attachment": {
                        "contentType": content_type,
                        "title": filename or f"email-attachment-{attachment_index}",
                        "data": base64.b64encode(payload).decode(),
                    }
                }
            ],
        }
        if patient_id:
            resource["subject"] = {"reference": f"Patient/{patient_id}"}
        resources.append(resource)
    return message_id, resources


class MailhogConnector:
    """Poll MailHog's local API and publish each new synthetic email once."""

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
        self._mongo: Any | None = None
        self._publisher: EventPublisher | None = None

    async def start(self) -> None:
        if not self.settings.kafka_enabled:
            raise RuntimeError("MailHog connector requires KAFKA_ENABLED=true")
        self._mongo = self._mongo_client_factory(self.settings.mongo_uri)
        await init_beanie(
            database=self._mongo[self.settings.mongo_database], document_models=[ProcessedMail]
        )
        self._publisher = self._publisher_factory(self.settings)
        await self._publisher.start()

    async def close(self) -> None:
        if self._publisher is not None:
            await self._publisher.stop()
            self._publisher = None
        if self._mongo is not None:
            self._mongo.close()
            self._mongo = None

    async def _messages(self) -> list[bytes]:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(self.settings.mailhog_api_url)
            response.raise_for_status()
        payload = response.json()
        raw_messages: list[bytes] = []
        for item in payload.get("items", []):
            raw = item.get("Raw", {}).get("Data")
            if isinstance(raw, str) and raw:
                raw_messages.append(raw.encode())
        return raw_messages

    async def process_once(self) -> int:
        if self._publisher is None:
            raise RuntimeError("MailHog connector has not been started")
        accepted = 0
        for raw in await self._messages():
            message_id, resources = resources_from_email(raw)
            if await ProcessedMail.find_one(ProcessedMail.message_id == message_id):
                continue
            for resource in resources:
                await self._publisher.publish_raw(RawFhirEvent(resource=resource, source="smtp"))
                accepted += 1
            await ProcessedMail(message_id=message_id).insert()
            logger.info(
                "mailhog_message_processed",
                message_id=message_id,
                resources=len(resources),
            )
        return accepted


async def run() -> None:
    connector = MailhogConnector(get_settings())
    await connector.start()
    try:
        while True:
            try:
                await connector.process_once()
            except Exception:
                logger.exception("mailhog_poll_failed")
            await asyncio.sleep(connector.settings.mailhog_poll_seconds)
    finally:
        await connector.close()


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
