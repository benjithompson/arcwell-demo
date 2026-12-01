"""The consumer contract of the Arcwell seams: what member-service, provider-service, claims-service,
payments-service and the portal web app need from their neighbours.

It runs against any implementation. Set one base URL for each seam; a suite without its URL is skipped.

  PAYER_URL, NPI_URL, CLEARINGHOUSE_URL, BANK_URL, CLINICAL_REVIEW_URL
      arcwell-partner-sim (all the same URL) or the BlazeMeter virtual services
  PORTAL_API_URL
      a gateway with Arcwell on (the real portal API), or the virtual service arcwell-portal-api
  TARGET_KIND=virtual
      adds the checks that only the virtual services pass (the portal-api-unavailable scenario)
  ALLOW_WRITES=1
      adds the portal claim submission. Against a real environment it uses one visit of the baseline member.

Standard library only (plus pytest).
"""
import json
import os
import time
import urllib.error
import urllib.request
import uuid

import pytest

VIRTUAL = os.environ.get("TARGET_KIND") == "virtual"
WRITES = os.environ.get("ALLOW_WRITES") == "1" or VIRTUAL


class Resp:
    def __init__(self, status, headers, raw, seconds):
        self.status, self.headers, self.raw, self.seconds = status, headers, raw, seconds

    def json(self):
        return json.loads(self.raw or b"null")


def request(method, url, body=None, headers=None, text=None, timeout=45):
    h = {"Accept": "application/json", "X-Correlation-Id": f"conf-{uuid.uuid4().hex[:12]}"}
    data = None
    if body is not None:
        data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
    if text is not None:
        data, h["Content-Type"] = text.encode(), "text/plain"
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    start = time.monotonic()
    for attempt in range(2):  # one retry on a transport error (cloud virtual services)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return Resp(r.status, r.headers, r.read(), time.monotonic() - start)
        except urllib.error.HTTPError as e:
            return Resp(e.code, e.headers, e.read(), time.monotonic() - start)
        except (urllib.error.URLError, TimeoutError):
            if attempt:
                raise


def base(name):
    url = os.environ.get(name, "").rstrip("/")
    if not url:
        pytest.skip(f"{name} is not set")
    return url


@pytest.fixture(scope="session")
def payer():
    return base("PAYER_URL")


@pytest.fixture(scope="session")
def npi():
    return base("NPI_URL")


@pytest.fixture(scope="session")
def clearinghouse():
    return base("CLEARINGHOUSE_URL")


@pytest.fixture(scope="session")
def bank():
    return base("BANK_URL")


@pytest.fixture(scope="session")
def review():
    return base("CLINICAL_REVIEW_URL")


@pytest.fixture(scope="session")
def portal():
    return base("PORTAL_API_URL") + "/arcwell/api/v1"
