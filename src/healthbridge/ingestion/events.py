from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class RawFhirEvent(BaseModel):
    """The stable queue envelope shared by all FHIR ingestion adapters."""

    event_id: str = Field(default_factory=lambda: str(uuid4()))
    resource: dict[str, Any]
    source: str
    received_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def digest(self) -> str:
        """Hash the canonical resource payload, not only its id, to preserve updates."""

        canonical = json.dumps(self.resource, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()
