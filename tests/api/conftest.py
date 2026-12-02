"""Arcwell API tests through the gateway. GATEWAY_URL and TEST_DATA_KEY come from the environment
(Demo Control sets them). Each test makes its own synthetic data pack, so tests do not share records."""
import os

import httpx
import pytest

GATEWAY = os.environ.get("GATEWAY_URL", "http://localhost:18200").rstrip("/")
KEY = os.environ.get("TEST_DATA_KEY", "dev-test-data-key")
API = GATEWAY + "/arcwell/api/v1"


@pytest.fixture(scope="session")
def http():
    with httpx.Client(timeout=30) as c:
        yield c


@pytest.fixture(scope="session")
def pack(http):
    def make(template, count=1):
        r = http.post(GATEWAY + "/arcwell/qe/test-data/v1/packs", headers={"X-Test-Data-Key": KEY},
                      json={"template": template, "count": count, "label": "api-tests"})
        assert r.status_code == 201, r.text
        return r.json()
    return make


def sign_in(http, email, role="member"):
    r = http.post(API + "/session", json={"email": email, "password": "demo-password", "role": role})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture(scope="session")
def harborview(http):
    return sign_in(http, "frontdesk@harborview.provider.arcwell.test", "provider")
