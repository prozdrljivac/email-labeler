"""Health endpoints (mirrors the MapHealthChecks calls in Program.cs)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import PlainTextResponse

from email_labeler.health.checks import run_checks

router = APIRouter()


@router.get("/health")
async def health(request: Request) -> Response:
    state: Any = request.app.state
    body = await run_checks(state.health_checks)
    status_code = 503 if body["status"] == "Unhealthy" else 200
    return Response(
        content=json.dumps(body, separators=(",", ":")),
        status_code=status_code,
        media_type="application/json",
    )


@router.get("/health/live")
async def live() -> Response:
    return PlainTextResponse("Healthy")
