from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, ClassVar
from uuid import uuid4

from beanie import Document
from fhir.resources.documentreference import DocumentReference
from fhir.resources.immunization import Immunization
from fhir.resources.observation import Observation
from fhir.resources.patient import Patient
from pydantic import BaseModel, Field
from pymongo import ASCENDING, IndexModel

FHIR_MODEL_TYPES: dict[str, type[BaseModel]] = {
    "Patient": Patient,
    "Observation": Observation,
    "Immunization": Immunization,
    "DocumentReference": DocumentReference,
}


class FhirValidationError(ValueError):
    """Raised when a supported FHIR R4 resource cannot be normalized."""


class StoredResource(Document):
    """Base fields shared by each typed FHIR resource collection."""

    fhir_id: str
    patient_id: str | None = None
    source: str = "api"
    raw: dict[str, Any]
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("fhir_id", ASCENDING)], unique=True),
            IndexModel([("patient_id", ASCENDING), ("updated_at", ASCENDING)]),
        ]


class PatientDocument(StoredResource):
    family_name: str | None = None
    given_names: list[str] = Field(default_factory=list)
    identifiers: list[str] = Field(default_factory=list)

    class Settings:
        name = "patients"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("fhir_id", ASCENDING)], unique=True),
            IndexModel([("identifiers", ASCENDING)]),
        ]


class ObservationDocument(StoredResource):
    status: str | None = None
    code: str | None = None

    class Settings:
        name = "observations"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("fhir_id", ASCENDING)], unique=True),
            IndexModel([("patient_id", ASCENDING), ("updated_at", ASCENDING)]),
            IndexModel([("code", ASCENDING)]),
        ]


class ImmunizationDocument(StoredResource):
    status: str | None = None
    vaccine_code: str | None = None

    class Settings:
        name = "immunizations"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("fhir_id", ASCENDING)], unique=True),
            IndexModel([("patient_id", ASCENDING), ("updated_at", ASCENDING)]),
        ]


class DocumentReferenceDocument(StoredResource):
    status: str | None = None
    document_type: str | None = None

    class Settings:
        name = "document_references"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("fhir_id", ASCENDING)], unique=True),
            IndexModel([("patient_id", ASCENDING), ("updated_at", ASCENDING)]),
        ]


class ProcessedEvent(Document):
    """An exact-payload receipt used to make queue delivery idempotent."""

    digest: str
    processed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "processed_events"
        indexes: ClassVar[list[IndexModel]] = [IndexModel([("digest", ASCENDING)], unique=True)]


class ProcessedMail(Document):
    """A MailHog message receipt so the polling connector is idempotent."""

    message_id: str
    processed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "processed_mail"
        indexes: ClassVar[list[IndexModel]] = [IndexModel([("message_id", ASCENDING)], unique=True)]


DocumentType = (
    PatientDocument | ObservationDocument | ImmunizationDocument | DocumentReferenceDocument
)

DOCUMENT_TYPES: dict[str, type[DocumentType]] = {
    "Patient": PatientDocument,
    "Observation": ObservationDocument,
    "Immunization": ImmunizationDocument,
    "DocumentReference": DocumentReferenceDocument,
}


def supported_resource_type(resource_type: str) -> str:
    for supported in FHIR_MODEL_TYPES:
        if supported.lower() == resource_type.lower():
            return supported
    raise FhirValidationError(f"Unsupported resourceType '{resource_type}'")


def _reference_id(reference: Any) -> str | None:
    value = getattr(reference, "reference", None)
    if not value:
        return None
    return str(value).split("/")[-1]


def _coding_code(concept: Any) -> str | None:
    codings = getattr(concept, "coding", None) or []
    return str(codings[0].code) if codings and codings[0].code else None


def normalize_resource(resource: dict[str, Any], source: str = "api") -> DocumentType:
    """Validate a FHIR R4 resource and return its typed persistence document."""

    resource_type = supported_resource_type(str(resource.get("resourceType", "")))
    model_type = FHIR_MODEL_TYPES[resource_type]
    try:
        # fhir.resources R4 currently retains a Pydantic v1-compatible public API;
        # accept its future v2 API without coupling our app models to either version.
        if hasattr(model_type, "model_validate"):
            parsed = model_type.model_validate(resource)
        else:
            parsed = model_type.parse_obj(resource)
    except Exception as exc:  # fhir.resources raises pydantic validation errors.
        raise FhirValidationError(str(exc)) from exc

    if hasattr(parsed, "model_dump"):
        raw = parsed.model_dump(mode="json", by_alias=True, exclude_none=True)
    else:
        # `dict()` may retain Decimal objects, which Mongo converts to BSON Decimal128.
        # Crossing the model's JSON boundary keeps stored FHIR content JSON-serializable.
        raw = json.loads(parsed.json(by_alias=True, exclude_none=True))
    fhir_id = str(parsed.id or uuid4())
    raw["id"] = fhir_id
    raw["resourceType"] = resource_type

    if resource_type == "Patient":
        names = parsed.name or []
        first_name = names[0] if names else None
        return PatientDocument(
            fhir_id=fhir_id,
            source=source,
            raw=raw,
            family_name=first_name.family if first_name else None,
            given_names=[str(name) for name in (first_name.given or [])] if first_name else [],
            identifiers=[str(item.value) for item in (parsed.identifier or []) if item.value],
        )

    patient_id = _reference_id(
        getattr(parsed, "subject", None) or getattr(parsed, "patient", None)
    )
    if resource_type == "Observation":
        return ObservationDocument(
            fhir_id=fhir_id,
            patient_id=patient_id,
            source=source,
            raw=raw,
            status=str(parsed.status) if parsed.status else None,
            code=_coding_code(parsed.code),
        )
    if resource_type == "Immunization":
        return ImmunizationDocument(
            fhir_id=fhir_id,
            patient_id=patient_id,
            source=source,
            raw=raw,
            status=str(parsed.status) if parsed.status else None,
            vaccine_code=_coding_code(parsed.vaccineCode),
        )
    return DocumentReferenceDocument(
        fhir_id=fhir_id,
        patient_id=patient_id,
        source=source,
        raw=raw,
        status=str(parsed.status) if parsed.status else None,
        document_type=_coding_code(parsed.type),
    )
