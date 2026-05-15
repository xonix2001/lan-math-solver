from fastapi.testclient import TestClient

from app.main import create_app


def test_health_endpoint_returns_ok():
    app = create_app({"TESTING": True, "CODEX_ENABLED": False})
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_adds_hsts_header_when_public_https_enabled():
    app = create_app({"TESTING": True, "CODEX_ENABLED": False, "PUBLIC_HTTPS": True})
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"
