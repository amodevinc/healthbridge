from __future__ import annotations

import asyncio
import secrets
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, status

from healthbridge.config import Settings
from healthbridge.demo import queue_synthetic_seed, send_synthetic_email

router = APIRouter(prefix="/demo", tags=["local demo"])


def _guard_demo_controls(request: Request, control_key: str | None) -> Settings:
    """Allow no-input replay controls only in the local development demo."""

    settings: Settings = request.app.state.settings
    if not settings.demo_controls_enabled or settings.environment != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Demo controls unavailable"
        )
    if not settings.demo_control_key or not control_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Demo key required")
    if not secrets.compare_digest(control_key, settings.demo_control_key):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid demo key")
    return settings


@router.post("/replay/seed", status_code=status.HTTP_202_ACCEPTED)
async def replay_synthetic_seed(
    request: Request,
    control_key: Annotated[str | None, Header(alias="X-Healthbridge-Demo-Key")] = None,
) -> dict[str, int | str]:
    """Queue the fixed synthetic FHIR seed; this route accepts no caller data."""

    _guard_demo_controls(request, control_key)
    event_ids = await queue_synthetic_seed(request.app.state.publisher, replay=True)
    return {"status": "accepted", "accepted": len(event_ids), "source": "demo-replay"}


@router.post("/replay/email", status_code=status.HTTP_202_ACCEPTED)
async def replay_synthetic_email(
    request: Request,
    control_key: Annotated[str | None, Header(alias="X-Healthbridge-Demo-Key")] = None,
) -> dict[str, int | str]:
    """Send the fixed synthetic MailHog message; this route accepts no caller data."""

    settings = _guard_demo_controls(request, control_key)
    await asyncio.to_thread(
        send_synthetic_email, settings.mailhog_smtp_host, settings.mailhog_smtp_port, True
    )
    return {"status": "accepted", "accepted": 1, "source": "smtp"}
