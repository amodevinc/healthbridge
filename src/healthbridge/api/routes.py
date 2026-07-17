from __future__ import annotations

import base64
from datetime import datetime
from typing import Annotated, Any

from beanie.operators import GT
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status

from healthbridge.models import (
    DOCUMENT_TYPES,
    FhirValidationError,
    normalize_resource,
    supported_resource_type,
)
from healthbridge.services.auth import Principal, require_scope
from healthbridge.services.repository import delete_resource, get_resource, upsert_resource

router = APIRouter(prefix="/fhir", tags=["FHIR R4"])
read_scope = Depends(require_scope("patient/*.read"))
write_scope = Depends(require_scope("patient/*.*"))


def _cursor_value(cursor: str | None) -> datetime | None:
    if cursor is None:
        return None
    try:
        return datetime.fromisoformat(base64.urlsafe_b64decode(cursor.encode()).decode())
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid cursor") from exc


def _encode_cursor(value: datetime) -> str:
    return base64.urlsafe_b64encode(value.isoformat().encode()).decode()


def _resource_response(document: Any) -> dict[str, Any]:
    return document.raw


@router.post("/{resource_type}", status_code=status.HTTP_201_CREATED)
async def create_or_update_resource(
    resource_type: str,
    resource: Annotated[dict[str, Any], Body()],
    _: Principal = write_scope,
) -> dict[str, Any]:
    try:
        canonical_type = supported_resource_type(resource_type)
        if resource.get("resourceType") != canonical_type:
            raise FhirValidationError("Path resource type must match resourceType in the body")
        stored, created = await upsert_resource(normalize_resource(resource))
    except FhirValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"created": created, "resource": _resource_response(stored)}


@router.get("/{resource_type}/{fhir_id}")
async def read_resource(
    resource_type: str,
    fhir_id: str,
    _: Principal = read_scope,
) -> dict[str, Any]:
    try:
        canonical_type = supported_resource_type(resource_type)
    except FhirValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    resource = await get_resource(canonical_type, fhir_id)
    if resource is None:
        raise HTTPException(status_code=404, detail="FHIR resource not found")
    return _resource_response(resource)


@router.get("/{resource_type}")
async def search_resources(
    resource_type: str,
    patient: str | None = Query(default=None, description="FHIR Patient id"),
    cursor: str | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    _: Principal = read_scope,
) -> dict[str, Any]:
    try:
        canonical_type = supported_resource_type(resource_type)
    except FhirValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    model = DOCUMENT_TYPES[canonical_type]
    filters: list[Any] = []
    if patient:
        filters.append(model.patient_id == patient)
    if after := _cursor_value(cursor):
        filters.append(GT(model.updated_at, after))
    records = await model.find(*filters).sort(+model.updated_at).limit(limit + 1).to_list()
    next_cursor = _encode_cursor(records[-1].updated_at) if len(records) > limit else None
    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "entry": [{"resource": _resource_response(record)} for record in records[:limit]],
        "next_cursor": next_cursor,
    }


@router.delete("/{resource_type}/{fhir_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_resource(
    resource_type: str,
    fhir_id: str,
    _: Principal = write_scope,
) -> Response:
    try:
        canonical_type = supported_resource_type(resource_type)
    except FhirValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not await delete_resource(canonical_type, fhir_id):
        raise HTTPException(status_code=404, detail="FHIR resource not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
