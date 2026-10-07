from __future__ import annotations

import asyncio

from healthbridge.config import get_settings
from healthbridge.demo import SYNTHETIC_RESOURCES, queue_synthetic_seed
from healthbridge.ingestion.kafka import KafkaPublisher


async def run() -> int:
    settings = get_settings()
    if not settings.kafka_enabled:
        raise RuntimeError("Demo seed requires KAFKA_ENABLED=true")
    publisher = KafkaPublisher(settings)
    await publisher.start()
    try:
        await queue_synthetic_seed(publisher)
    finally:
        await publisher.stop()
    return len(SYNTHETIC_RESOURCES)


def main() -> None:
    count = asyncio.run(run())
    print(f"Queued {count} synthetic FHIR resources.")


if __name__ == "__main__":
    main()
