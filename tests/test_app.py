from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


def test_cors_allows_only_local_frontend():
    ok = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:5173"
    bad = client.get("/health", headers={"Origin": "https://example.com"})
    assert "access-control-allow-origin" not in bad.headers


def test_unknown_route_uses_common_error_shape():
    assert client.get("/nope").json() == {"error": {"message": "Not Found"}}
