"""Tests for health endpoint, API prefixing, and standardized error responses."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import app, create_app

client = TestClient(app)


def test_health_returns_200_and_ok_payload() -> None:
    """GET /api/v1/health returns HTTP 200 and {"status": "ok"}."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_version_prefix_is_enforced() -> None:
    """Unprefixed /health is not mounted and returns standardized 404."""
    response = client.get("/health")
    assert response.status_code == 404
    body = response.json()
    assert "error" in body
    assert body["error"]["code"] == "NOT_FOUND"
    assert isinstance(body["error"]["message"], str)


def test_custom_api_prefix_from_settings() -> None:
    """Application factory respects API_V1_PREFIX setting."""
    custom_app = create_app(Settings(API_V1_PREFIX="/api/v2"))
    custom_client = TestClient(custom_app)

    assert custom_client.get("/api/v2/health").status_code == 200
    assert custom_client.get("/api/v1/health").status_code == 404


def test_method_not_allowed_returns_standard_error_format() -> None:
    """Invalid HTTP method returns consistent error envelope."""
    response = client.post("/api/v1/health")
    assert response.status_code == 405
    body = response.json()
    assert set(body.keys()) == {"error"}
    assert body["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert isinstance(body["error"]["message"], str)


def test_unhandled_exception_returns_safe_internal_error() -> None:
    """Unhandled exceptions return 500 with safe envelope and no stack trace."""
    test_app = create_app()

    @test_app.get("/api/v1/_boom")
    async def boom() -> None:
        raise RuntimeError("secret-internal-detail")

    error_client = TestClient(test_app, raise_server_exceptions=False)
    response = error_client.get("/api/v1/_boom")
    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "INTERNAL_SERVER_ERROR",
            "message": "An unexpected error occurred.",
        }
    }
    assert "secret-internal-detail" not in response.text
