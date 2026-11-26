from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from shop_common.db import Database
from shop_common.errors import problem_response
from shop_common.logging import get_logger

log = get_logger("shop.health")
router = APIRouter(tags=["health"])


class HealthStatus(BaseModel):
    status: str
    service: str


@router.get("/health", response_model=HealthStatus, summary="Liveness probe")
async def health(request: Request) -> HealthStatus:
    return HealthStatus(status="ok", service=request.app.state.settings.service_name)


@router.get("/ready", response_model=HealthStatus, summary="Readiness probe (checks the DB)")
async def ready(request: Request) -> HealthStatus | JSONResponse:
    db: Database = request.app.state.db
    try:
        await db.ping()
    except Exception as exc:
        log.warning("readiness_failed", error=str(exc))
        return problem_response(request, 503, detail="Database is not reachable")
    return HealthStatus(status="ready", service=request.app.state.settings.service_name)
