from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx


class HapiFhirClient:
    """Read synthetic bundles from the public HAPI FHIR R4 test server."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    async def patient_everything(self, patient_id: str) -> list[dict[str, Any]]:
        path = f"{self.base_url}/Patient/{quote(patient_id, safe='')}/$everything"
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(path, headers={"Accept": "application/fhir+json"})
            bundle = response.raise_for_status().json()
        return [entry["resource"] for entry in bundle.get("entry", []) if "resource" in entry]
