from beanie import init_beanie
from mongomock_motor import AsyncMongoMockClient

from healthbridge.ingestion.events import RawFhirEvent
from healthbridge.ingestion.smart_card import decode_numeric_shc, resources_from_card_claims
from healthbridge.models import (
    DocumentReferenceDocument,
    ImmunizationDocument,
    ObservationDocument,
    PatientDocument,
    ProcessedEvent,
)
from healthbridge.worker import process_event


def test_decodes_smart_health_card_numeric_representation() -> None:
    compact_jws = "eyJhbGciOiJSUzI1NiJ9.eyJpc3MiOiJodHRwczovL2V4YW1wbGUudGVzdCJ9.signature"
    numeric = "".join(f"{ord(character) - 45:02d}" for character in compact_jws)
    assert decode_numeric_shc(f"shc:/{numeric}") == compact_jws


def test_extracts_resources_from_verified_card_claims() -> None:
    claims = {
        "vc": {
            "credentialSubject": {
                "fhirBundle": {
                    "resourceType": "Bundle",
                    "entry": [{"resource": {"resourceType": "Patient", "id": "ada"}}],
                }
            }
        }
    }
    assert resources_from_card_claims(claims) == [{"resourceType": "Patient", "id": "ada"}]


async def test_worker_deduplicates_an_identical_event_payload() -> None:
    mongo = AsyncMongoMockClient()
    await init_beanie(
        database=mongo.healthbridge_worker_test,
        document_models=[
            PatientDocument,
            ObservationDocument,
            ImmunizationDocument,
            DocumentReferenceDocument,
            ProcessedEvent,
        ],
    )
    event = RawFhirEvent(
        source="test",
        resource={
            "resourceType": "Patient",
            "id": "grace-hopper",
            "name": [{"family": "Hopper", "given": ["Grace"]}],
        },
    )
    assert await process_event(event) is True
    assert await process_event(event) is False
    mongo.close()
