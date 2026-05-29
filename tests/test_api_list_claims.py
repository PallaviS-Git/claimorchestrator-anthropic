"""FastAPI tests for GET /claims."""

import pytest
from fastapi.testclient import TestClient

from api.main import app


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_list_claims_endpoint_empty(client):
    # lifespan runs on TestClient enter - orchestrator is initialized
    response = client.get("/claims")
    assert response.status_code == 200
    body = response.json()
    assert "total" in body
    assert "claims" in body
    assert isinstance(body["claims"], list)


def test_list_claims_invalid_status(client):
    response = client.get("/claims", params={"status": "not_a_status"})
    assert response.status_code == 400
