from __future__ import annotations

from datetime import UTC, datetime

from healthbridge.models import DOCUMENT_TYPES, DocumentType


async def upsert_resource(document: DocumentType) -> tuple[DocumentType, bool]:
    """Persist a normalized resource by FHIR id and report whether it was created."""

    document_type = type(document)
    existing = await document_type.find_one(document_type.fhir_id == document.fhir_id)
    if existing is None:
        await document.insert()
        return document, True

    existing.raw = document.raw
    existing.patient_id = document.patient_id
    existing.source = document.source
    existing.updated_at = datetime.now(UTC)
    protected_fields = {
        "id",
        "revision_id",
        "created_at",
        "updated_at",
        "raw",
        "patient_id",
        "source",
    }
    for field in type(document).model_fields:
        if field not in protected_fields:
            setattr(existing, field, getattr(document, field))
    await existing.save()
    return existing, False


async def get_resource(resource_type: str, fhir_id: str) -> DocumentType | None:
    model = DOCUMENT_TYPES[resource_type]
    return await model.find_one(model.fhir_id == fhir_id)


async def delete_resource(resource_type: str, fhir_id: str) -> bool:
    resource = await get_resource(resource_type, fhir_id)
    if resource is None:
        return False
    await resource.delete()
    return True
