from fastapi.testclient import TestClient
from sales_api.main import create_app
from sales_core.settings import Settings


def test_healthz_reports_the_deployed_version() -> None:
    client = TestClient(create_app(Settings(_env_file=None, app_version="abc123")))

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "app_version": "abc123"}
