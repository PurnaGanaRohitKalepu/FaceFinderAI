from fastapi.testclient import TestClient

from app.api import health as health_module
from app.main import app


client = TestClient(app)


def test_root_endpoint() -> None:
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["name"] == "FaceFinder AI"
    assert data["health"] == "/health"


def test_health_endpoint_ok(monkeypatch) -> None:
    monkeypatch.setattr(health_module, "check_postgres_health", lambda: (True, True, None))
    monkeypatch.setattr(health_module, "check_redis_health", lambda: (True, None))

    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["services"]["postgres"]["status"] == "up"
    assert data["services"]["redis"]["status"] == "up"


def test_health_endpoint_degraded(monkeypatch) -> None:
    monkeypatch.setattr(health_module, "check_postgres_health", lambda: (False, False, "connection refused"))
    monkeypatch.setattr(health_module, "check_redis_health", lambda: (True, None))

    response = client.get("/health")
    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "degraded"
    assert data["services"]["postgres"]["status"] == "down"


def test_health_endpoint_ok_without_redis_in_production(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        monkeypatch.setattr(health_module, "check_postgres_health", lambda: (True, True, None))
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert data["services"]["postgres"]["status"] == "up"
        assert data["services"]["redis"]["status"] == "optional"
    finally:
        get_settings.cache_clear()
