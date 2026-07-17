from __future__ import annotations

import json
from typing import Protocol

from aiokafka import AIOKafkaProducer
from opentelemetry.propagate import inject

from healthbridge.config import Settings
from healthbridge.ingestion.events import RawFhirEvent


class EventPublisher(Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def publish_raw(self, event: RawFhirEvent) -> None: ...

    async def publish_dead_letter(self, event: RawFhirEvent, error: str) -> None: ...


class KafkaPublisher:
    """A small publisher boundary so API adapters never know Kafka details."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._producer: AIOKafkaProducer | None = None

    async def start(self) -> None:
        self._producer = AIOKafkaProducer(
            bootstrap_servers=self.settings.kafka_bootstrap_servers,
            acks="all",
            enable_idempotence=True,
        )
        await self._producer.start()

    async def stop(self) -> None:
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    async def publish_raw(self, event: RawFhirEvent) -> None:
        if self._producer is None:
            raise RuntimeError("Kafka publisher has not been started")
        headers: dict[str, str] = {}
        inject(headers)
        await self._producer.send_and_wait(
            self.settings.kafka_raw_topic,
            event.model_dump_json().encode(),
            key=event.digest.encode(),
            headers=[(name, value.encode()) for name, value in headers.items()],
        )

    async def publish_dead_letter(self, event: RawFhirEvent, error: str) -> None:
        if self._producer is None:
            raise RuntimeError("Kafka publisher has not been started")
        payload = event.model_dump(mode="json") | {"error": error}
        headers: dict[str, str] = {}
        inject(headers)
        await self._producer.send_and_wait(
            self.settings.kafka_dead_letter_topic,
            json.dumps(payload).encode(),
            key=event.digest.encode(),
            headers=[(name, value.encode()) for name, value in headers.items()],
        )


class NullPublisher:
    """Explicit local/test mode: APIs work without silently attempting a broker."""

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def publish_raw(self, event: RawFhirEvent) -> None:
        return None

    async def publish_dead_letter(self, event: RawFhirEvent, error: str) -> None:
        return None
