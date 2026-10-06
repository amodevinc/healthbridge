from __future__ import annotations

from email.message import EmailMessage

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from mongomock_motor import AsyncMongoMockClient

from healthbridge.app import create_app
from healthbridge.config import Settings
from healthbridge.connectors.mailhog import resources_from_email
from healthbridge.demo import SYNTHETIC_RESOURCES, build_synthetic_email
from healthbridge.ingestion.events import RawFhirEvent
from healthbridge.ingestion.kafka import EventPublisher
from healthbridge.models import normalize_resource
from healthbridge.services.mcp import HealthbridgeMcpService
from healthbridge.services.repository import upsert_resource


class RecordingPublisher(EventPublisher):
    def __init__(self) -> None:
        self.events: list[RawFhirEvent] = []

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def publish_raw(self, event: RawFhirEvent) -> None:
        self.events.append(event)

    async def publish_dead_letter(self, event: RawFhirEvent, error: str) -> None:
        raise AssertionError("Dead-letter publishing is not expected in this test")


async def test_status_summary_exposes_only_operational_metadata(client: AsyncClient) -> None:
    patient = {
        "resourceType": "Patient",
        "id": "synthetic-ada",
        "name": [{"family": "Lovelace", "given": ["Ada"]}],
    }
    assert (await client.post("/fhir/Patient", json=patient)).status_code == 201

    response = await client.get("/status/summary")
    assert response.status_code == 200
    body = response.json()
    assert body["resource_counts"]["Patient"] == 1
    assert body["demo_controls_enabled"] is False
    assert body["recent_ingests"] == [
        {
            "resource_type": "Patient",
            "source": "api",
            "ingested_at": body["recent_ingests"][0]["ingested_at"],
        }
    ]
    assert "synthetic-ada" not in str(body)
    assert "Lovelace" not in str(body)


async def test_demo_controls_are_disabled_by_default(client: AsyncClient) -> None:
    response = await client.post("/demo/replay/seed")
    assert response.status_code == 404


async def test_enabled_demo_controls_queue_only_fixed_synthetic_fixtures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mongo = AsyncMongoMockClient()
    app = create_app(
        Settings(
            mongo_uri="mongodb://not-used",
            mongo_database="healthbridge_demo_controls_test",
            auth_disabled=True,
            demo_controls_enabled=True,
            demo_control_key="test-demo-key",
        ),
        mongo_client_factory=lambda _: mongo,
    )
    publisher = RecordingPublisher()
    smtp_calls: list[tuple[str, int]] = []

    def fake_send_synthetic_email(host: str, port: int, replay: bool = False) -> None:
        assert replay is True
        smtp_calls.append((host, port))

    monkeypatch.setattr("healthbridge.api.demo.send_synthetic_email", fake_send_synthetic_email)
    async with LifespanManager(app):
        app.state.publisher = publisher
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as demo_client:
            assert (await demo_client.post("/demo/replay/seed")).status_code == 401
            assert (
                await demo_client.post(
                    "/demo/replay/seed", headers={"X-Healthbridge-Demo-Key": "incorrect"}
                )
            ).status_code == 401

            seed = await demo_client.post(
                "/demo/replay/seed", headers={"X-Healthbridge-Demo-Key": "test-demo-key"}
            )
            assert seed.status_code == 202
            assert seed.json() == {"status": "accepted", "accepted": 3, "source": "demo-replay"}
            assert [event.source for event in publisher.events] == ["demo-replay"] * 3
            assert [event.resource["id"] for event in publisher.events] == [
                resource["id"] for resource in SYNTHETIC_RESOURCES
            ]
            assert all(
                event.resource["meta"]["tag"][0]["code"].startswith("replay-")
                for event in publisher.events
            )

            email = await demo_client.post(
                "/demo/replay/email", headers={"X-Healthbridge-Demo-Key": "test-demo-key"}
            )
            assert email.status_code == 202
            assert email.json() == {"status": "accepted", "accepted": 1, "source": "smtp"}
            assert smtp_calls == [("mailhog", 1025)]

            summary = await demo_client.get("/status/summary")
            assert summary.json()["demo_controls_enabled"] is True


async def test_mcp_service_reads_timeline_and_queues_explicitly_synthetic_document() -> None:
    mongo = AsyncMongoMockClient()
    publisher = RecordingPublisher()
    service = HealthbridgeMcpService(
        Settings(
            mongo_uri="mongodb://not-used",
            mongo_database="healthbridge_mcp_test",
            kafka_enabled=True,
            mcp_write_enabled=True,
        ),
        mongo_client_factory=lambda _: mongo,
        publisher_factory=lambda _: publisher,
    )
    await service.start()
    try:
        await upsert_resource(
            normalize_resource(
                {
                    "resourceType": "Patient",
                    "id": "synthetic-ada",
                    "identifier": [{"system": "https://example.test/mrn", "value": "SYN-001"}],
                    "name": [{"family": "Lovelace", "given": ["Ada"]}],
                }
            )
        )
        await upsert_resource(
            normalize_resource(
                {
                    "resourceType": "Observation",
                    "id": "synthetic-ada-heart-rate",
                    "status": "final",
                    "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4"}]},
                    "subject": {"reference": "Patient/synthetic-ada"},
                }
            )
        )

        assert [patient["id"] for patient in await service.find_patient("syn-001")] == [
            "synthetic-ada"
        ]
        timeline = await service.get_patient_timeline("synthetic-ada")
        assert timeline["patient"]["id"] == "synthetic-ada"
        assert timeline["timeline"][0]["resource_type"] == "Observation"

        accepted = await service.ingest_document(
            patient_id="synthetic-ada",
            title="Synthetic note",
            content="This is test data only.",
            synthetic=True,
        )
        assert accepted["status"] == "accepted"
        assert publisher.events[0].resource["resourceType"] == "DocumentReference"
        assert publisher.events[0].resource["subject"] == {"reference": "Patient/synthetic-ada"}

        with pytest.raises(ValueError, match="explicitly marked synthetic"):
            await service.ingest_document(
                patient_id="synthetic-ada",
                title="Rejected",
                content="No acknowledgement",
            )
    finally:
        await service.close()


def test_mailhog_attachment_adapter_extracts_fhir_and_wraps_other_attachments() -> None:
    message = EmailMessage()
    message["Message-ID"] = "<synthetic-mail-1@example.test>"
    message["X-Healthbridge-Patient"] = "synthetic-ada"
    message.set_content("Synthetic inbox message")
    message.add_attachment(
        b'{"resourceType":"Patient","id":"synthetic-grace","name":[{"family":"Hopper"}]}',
        maintype="application",
        subtype="fhir+json",
        filename="patient.json",
    )
    message.add_attachment(
        "Synthetic lab note.",
        subtype="plain",
        filename="synthetic-note.txt",
    )

    message_id, resources = resources_from_email(message.as_bytes())

    assert message_id == "<synthetic-mail-1@example.test>"
    assert resources[0]["resourceType"] == "Patient"
    assert resources[0]["id"] == "synthetic-grace"
    assert resources[1]["resourceType"] == "DocumentReference"
    assert resources[1]["subject"] == {"reference": "Patient/synthetic-ada"}
    assert resources[1]["content"][0]["attachment"]["title"] == "synthetic-note.txt"


def test_demo_seed_resources_are_valid_fhir() -> None:
    for resource in SYNTHETIC_RESOURCES:
        assert normalize_resource(resource).raw["resourceType"] == resource["resourceType"]


def test_synthetic_email_is_explicitly_marked_as_demo_data() -> None:
    message = build_synthetic_email()
    assert message["Message-ID"] == "<healthbridge-synthetic-demo-email@healthbridge.example>"
    assert message["X-Healthbridge-Patient"] == "ada-lovelace"
    assert "Not clinical data" in message.get_body(preferencelist=("plain",)).get_content()


def test_replayed_email_receives_a_new_synthetic_message_id() -> None:
    assert build_synthetic_email(replay=True)["Message-ID"] != build_synthetic_email()["Message-ID"]
