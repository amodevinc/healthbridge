"""Replay five synthetic requests through the ASGI app and worker, without services."""

import argparse
import asyncio
import json
from pathlib import Path

from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from mongomock_motor import AsyncMongoMockClient

from healthbridge.app import create_app
from healthbridge.config import Settings
from healthbridge.ingestion.events import RawFhirEvent
from healthbridge.ingestion.kafka import NullPublisher
from healthbridge.models import ObservationDocument, ProcessedEvent
from healthbridge.worker import handle_delivery

DOCS = Path(__file__).resolve().parents[1] / "docs"
RESOURCE_ID = "obs-014"


def deliveries(*, with_note: bool = False):
    original = {
        "resourceType": "Observation",
        "id": RESOURCE_ID,
        "code": {"text": "Synthetic counter"},
        "status": "final",
        "valueInteger": 12,
    }
    corrected = original | {"status": "corrected", "valueInteger": 18}
    late = original | {"note": [{"text": "Backfill"}]} if with_note else original
    invalid = corrected | {"valueInteger": 21}
    del invalid["status"]
    return [
        ("Original", original),
        ("Duplicate", dict(reversed(original.items()))),
        ("Correction", corrected),
        ("Late copy", late),
        ("No status", invalid),
    ]


class Recorder(NullPublisher):
    """Capture only synthetic envelopes. Discard error text and random metadata."""

    def __init__(self):
        self.raw: list[str] = []
        self.dead_letters: list[str] = []

    async def publish_raw(self, event: RawFhirEvent) -> None:
        self.raw.append(event.model_dump_json())

    async def publish_dead_letter(self, event: RawFhirEvent, error: str) -> None:
        self.dead_letters.append(event.event_id)


async def capture(*, with_note: bool = False) -> list[dict]:
    settings = Settings(
        mongo_uri="mongodb://not-used",
        mongo_database="healthbridge_replay",
        auth_disabled=True,
        kafka_enabled=False,
        otel_enabled=False,
    )
    app = create_app(settings, mongo_client_factory=lambda _: AsyncMongoMockClient())
    bus = Recorder()
    rows = []
    async with LifespanManager(app):
        app.state.publisher = bus
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            for name, payload in deliveries(with_note=with_note):
                response = await client.post("/ingest/fhir", json=payload)
                response.raise_for_status()
                event = RawFhirEvent.model_validate_json(bus.raw.pop())
                if event.event_id != response.json()["event_id"] or bus.raw:
                    raise RuntimeError("Expected one matching envelope per request")
                result = await handle_delivery(event, bus)
                read = await client.get(f"/fhir/Observation/{RESOURCE_ID}")
                read.raise_for_status()
                rows.append(
                    {
                        "name": name,
                        "incoming": event.resource,
                        "digest": event.digest[:12],
                        "http": response.status_code,
                        "outcome": result.outcome,
                        "attempts": result.attempts,
                        "stored": read.json(),
                        "records": await ObservationDocument.count(),
                        "receipts": await ProcessedEvent.count(),
                        "dead_letters": len(bus.dead_letters),
                    }
                )
    return rows


async def compare() -> dict[str, list[dict]]:
    """Change only the fourth request, starting each run with an empty database."""
    return {"exact": await capture(), "noted": await capture(with_note=True)}


def artifacts(runs: dict[str, list[dict]]) -> dict[str, str]:
    from examples.chart import chart

    path = DOCS / "replay.html"
    html = path.read_text(encoding="utf-8")
    start = '<script type="application/json" id="events">'
    head, _, rest = html.partition(start)
    _, end, tail = rest.partition("</script>")
    if not end:
        raise ValueError("Missing replay data block")
    data = json.dumps(runs, ensure_ascii=True, indent=2).replace("<", r"\u003c")
    return {
        "trace.svg": chart(runs, mobile=False),
        "trace-mobile.svg": chart(runs, mobile=True),
        path.name: f"{head}{start}\n{data}\n{end}{tail}",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="Refresh figures and offline replay")
    mode.add_argument("--check", action="store_true", help="Fail if any captured output is stale")
    args = parser.parse_args()
    runs = asyncio.run(compare())
    for scenario, rows in runs.items():
        print(f"Delivery 04 · {scenario}")
        for i, row in enumerate(rows, 1):
            print(
                f"{i:02}  {row['name']:<12} HTTP {row['http']}  {row['outcome']:<12}"
                f"  attempts={row['attempts']}  stored={row['stored']['valueInteger']}"
                f"  receipts={row['receipts']}  dead_letters={row['dead_letters']}"
            )
    if not (args.check or args.write):
        return
    for name, content in artifacts(runs).items():
        path = DOCS / name
        if args.write:
            path.write_text(content, encoding="utf-8")
            print(f"WROTE {name}")
        elif not path.is_file() or path.read_text(encoding="utf-8") != content:
            raise SystemExit(f"STALE {name} · run uv run python -m examples.replay --write")
        else:
            print(f"PASS {name}")


if __name__ == "__main__":
    main()
