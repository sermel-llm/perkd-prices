from fastapi.testclient import TestClient

from tracker import __version__
from tracker.app import app


def test_health_returns_ok_and_version():
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}
