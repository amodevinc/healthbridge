from __future__ import annotations

from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)

from healthbridge.ingestion.events import RawFhirEvent
from healthbridge.ingestion.hapi import HapiFhirClient
from healthbridge.ingestion.smart_card import (
    SmartCardError,
    decode_numeric_shc,
    read_qr_image,
    resources_from_card_claims,
)
from healthbridge.models import FHIR_MODEL_TYPES
from healthbridge.services.auth import Principal, require_scope

router = APIRouter(prefix="/ingest", tags=["ingestion"])
write_scope = Depends(require_scope("patient/*.*"))


async def _publish_resources(request: Request, resources: list[dict[str, Any]], source: str) -> int:
    supported = [
        resource
        for resource in resources
        if resource.get("resourceType") in FHIR_MODEL_TYPES
    ]
    for resource in supported:
        event = RawFhirEvent(resource=resource, source=source)
        await request.app.state.publisher.publish_raw(event)
    return len(supported)


@router.post("/fhir", status_code=status.HTTP_202_ACCEPTED)
async def ingest_fhir_resource(
    request: Request,
    resource: Annotated[dict[str, Any], Body()],
    source: str = Query(default="api"),
    _: Principal = write_scope,
) -> dict[str, str]:
    if resource.get("resourceType") not in FHIR_MODEL_TYPES:
        raise HTTPException(status_code=422, detail="Unsupported FHIR resourceType")
    event = RawFhirEvent(resource=resource, source=source)
    await request.app.state.publisher.publish_raw(event)
    return {"event_id": event.event_id, "status": "accepted"}


@router.post("/hapi/patient/{patient_id}", status_code=status.HTTP_202_ACCEPTED)
async def ingest_hapi_patient(
    patient_id: str,
    request: Request,
    _: Principal = write_scope,
) -> dict[str, int]:
    client = HapiFhirClient(request.app.state.settings.hapi_fhir_base_url)
    try:
        resources = await client.patient_everything(patient_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="HAPI FHIR test server request failed") from exc
    count = await _publish_resources(request, resources, source="hapi")
    return {"accepted": count}


@router.post("/smart-card", status_code=status.HTTP_202_ACCEPTED)
async def ingest_smart_health_card(
    request: Request,
    image: Annotated[UploadFile, File(description="QR image containing an shc:/ URI")],
    _: Principal = write_scope,
) -> dict[str, int]:
    try:
        compact_jws = decode_numeric_shc(read_qr_image(await image.read()))
        claims = await request.app.state.smart_card_verifier.verify(compact_jws)
        resources = resources_from_card_claims(claims)
    except SmartCardError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    count = await _publish_resources(request, resources, source="smart-health-card")
    return {"accepted": count}
