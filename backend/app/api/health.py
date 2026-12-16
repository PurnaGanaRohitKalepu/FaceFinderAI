from datetime import datetime, timezone
from fastapi import APIRouter, Response, status
from pydantic import BaseModel
import redis

from app.core.config import get_settings
from app.db.session import check_postgres_health

router = APIRouter(tags=["health"])


class ServiceStatus(BaseModel):
    status: str
    detail: str | None = None


class HealthResponse(BaseModel):
    status: str
    app: str
    environment: str
    timestamp: str
    services: dict[str, ServiceStatus]


def check_redis_health() -> tuple[bool, str | None]:
    """Ping Redis broker to verify connectivity when configured."""
    settings = get_settings()
    if not settings.redis_url or (
        settings.app_env == "production" and "localhost" in settings.redis_url
    ):
        return False, "optional (not configured)"
    try:
        client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1)
        client.ping()
        return True, None
    except Exception as exc:
        return False, str(exc)


@router.get("/health", response_model=HealthResponse)
def health_check(response: Response) -> HealthResponse:
    """Return overall API health along with PostgreSQL (pgvector) and optional Redis status."""
    settings = get_settings()

    pg_ok, pgvector_ok, pg_err = check_postgres_health()
    redis_ok, redis_err = check_redis_health()

    if pg_ok and pgvector_ok:
        pg_status = ServiceStatus(status="up", detail="pgvector enabled")
    elif pg_ok:
        pg_status = ServiceStatus(status="degraded", detail="pgvector extension missing")
    else:
        pg_status = ServiceStatus(status="down", detail=pg_err)

    redis_status = (
        ServiceStatus(status="up")
        if redis_ok
        else ServiceStatus(status="optional", detail=redis_err)
    )

    overall_ok = pg_ok and pgvector_ok
    if not overall_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponse(
        status="ok" if overall_ok else "degraded",
        app=settings.app_name,
        environment=settings.app_env,
        timestamp=datetime.now(timezone.utc).isoformat(),
        services={
            "postgres": pg_status,
            "redis": redis_status,
        },
    )
