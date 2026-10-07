from __future__ import annotations

import smtplib
from copy import deepcopy
from email.message import EmailMessage
from uuid import uuid4

from healthbridge.ingestion.events import RawFhirEvent
from healthbridge.ingestion.kafka import EventPublisher

SYNTHETIC_RESOURCES = (
    {
        "resourceType": "Patient",
        "id": "ada-lovelace",
        "identifier": [{"system": "https://healthbridge.example/mrn", "value": "SYN-001"}],
        "name": [{"family": "Lovelace", "given": ["Ada"]}],
        "gender": "female",
    },
    {
        "resourceType": "Observation",
        "id": "ada-heart-rate-1",
        "status": "final",
        "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4"}]},
        "subject": {"reference": "Patient/ada-lovelace"},
        "valueQuantity": {"value": 72, "unit": "beats/minute"},
    },
    {
        "resourceType": "Immunization",
        "id": "ada-immunization-1",
        "status": "completed",
        "vaccineCode": {"coding": [{"system": "http://hl7.org/fhir/sid/cvx", "code": "207"}]},
        "patient": {"reference": "Patient/ada-lovelace"},
        "occurrenceDateTime": "2024-01-15",
    },
)


async def queue_synthetic_seed(publisher: EventPublisher, replay: bool = False) -> list[str]:
    """Queue the fixed, FHIR-valid demo resources through the normal pipeline."""

    event_ids: list[str] = []
    for resource in SYNTHETIC_RESOURCES:
        queued_resource = deepcopy(resource)
        source = "demo-seed"
        if replay:
            source = "demo-replay"
            queued_resource["meta"] = {
                "tag": [
                    {
                        "system": "https://healthbridge.example/demo",
                        "code": f"replay-{uuid4()}",
                    }
                ]
            }
        event = RawFhirEvent(resource=queued_resource, source=source)
        await publisher.publish_raw(event)
        event_ids.append(event.event_id)
    return event_ids


def build_synthetic_email(replay: bool = False) -> EmailMessage:
    """Create the one fixed synthetic MailHog message used by all demo paths."""

    message = EmailMessage()
    message["From"] = "synthetic-lab@healthbridge.example"
    message["To"] = "ingest@healthbridge.example"
    message["Subject"] = "Synthetic lab note for demo"
    message["Message-ID"] = (
        f"<healthbridge-synthetic-replay-{uuid4()}@healthbridge.example>"
        if replay
        else "<healthbridge-synthetic-demo-email@healthbridge.example>"
    )
    message["X-Healthbridge-Patient"] = "ada-lovelace"
    message.set_content("Synthetic attachment for the Healthbridge demo. Not clinical data.")
    message.add_attachment(
        "Synthetic note: sample received by the demonstration connector.\n",
        subtype="plain",
        filename="synthetic-lab-note.txt",
    )
    return message


def send_synthetic_email(host: str, port: int, replay: bool = False) -> None:
    """Deliver the fixed synthetic email to the configured local SMTP sink."""

    with smtplib.SMTP(host, port) as smtp:
        smtp.send_message(build_synthetic_email(replay=replay))
