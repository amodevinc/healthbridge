from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from healthbridge.models import DOCUMENT_TYPES, ProcessedMail

router = APIRouter(prefix="/status", tags=["operations"])


@router.get("/summary")
async def pipeline_summary(
    request: Request,
    recent_limit: int = Query(default=12, ge=1, le=50),
) -> dict[str, Any]:
    """Return operational metadata for the public demo dashboard.

    This route intentionally excludes resource bodies, FHIR ids, and patient
    references. It is safe for an unauthenticated status display while FHIR
    read routes continue to require a scoped token.
    """

    app_settings = request.app.state.settings
    resource_counts: dict[str, int] = {}
    recent_ingests: list[dict[str, str]] = []
    for resource_type, model in DOCUMENT_TYPES.items():
        resource_counts[resource_type] = await model.count()
        records = await model.find_all().sort(-model.updated_at).limit(recent_limit).to_list()
        recent_ingests.extend(
            {
                "resource_type": resource_type,
                "source": record.source,
                "ingested_at": record.updated_at.isoformat(),
            }
            for record in records
        )

    recent_ingests.sort(key=lambda item: item["ingested_at"], reverse=True)
    return {
        "resource_counts": resource_counts,
        "processed_mail": await ProcessedMail.count(),
        "recent_ingests": recent_ingests[:recent_limit],
        "demo_controls_enabled": app_settings.demo_controls_enabled
        and app_settings.environment == "development",
    }
