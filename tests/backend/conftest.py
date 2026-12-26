import os, sys, tempfile
from pathlib import Path
# Isolated data dir + no external image downloads during tests
os.environ["BROCHURE_DATA_DIR"] = tempfile.mkdtemp(prefix="brochure-test-")
os.environ["BROCHURE_SECRET"] = "test-only-signing-key-0123456789abcdef"
os.environ["BROCHURE_DOWNLOAD_IMAGES"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import pytest
from fastapi.testclient import TestClient
from app.main import app

@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c

_counter = [0]
def register(client, org="Org"):
    _counter[0] += 1
    n = _counter[0]
    r = client.post("/api/auth/register", json={
        "org_name": f"{org} {n}", "name": f"User {n}",
        "email": f"user{n}@example.com", "password": "password123"})
    assert r.status_code == 200, r.text
    data = r.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data

@pytest.fixture()
def org_a(client):
    return register(client, "Alpha")

@pytest.fixture()
def org_b(client):
    return register(client, "Beta")
