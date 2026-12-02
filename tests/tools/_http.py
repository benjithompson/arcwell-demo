"""Small HTTP helper for the Arcwell test tools (standard library only)."""
import json
import os
import sys
import urllib.error
import urllib.request

GATEWAY = os.environ.get("GATEWAY_URL", "http://localhost:18200").rstrip("/")
KEY = os.environ.get("TEST_DATA_KEY", "")


def call(method, path, body=None, text=None, headers=None, timeout=120):
    h = {"Accept": "application/json", **(headers or {})}
    data = None
    if body is not None:
        data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
    if text is not None:
        data, h["Content-Type"] = text.encode(), "text/plain"
    req = urllib.request.Request(GATEWAY + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw.decode())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode("utf-8", "replace")
    except urllib.error.URLError as e:
        sys.exit(f"The gateway at {GATEWAY} does not answer: {e.reason}")


def make_pack(template, count=1):
    if not KEY:
        sys.exit("TEST_DATA_KEY is not set.")
    code, body = call("POST", "/arcwell/qe/test-data/v1/packs", {"template": template, "count": count, "label": "demo-control"},
                      headers={"X-Test-Data-Key": KEY})
    if code != 201:
        sys.exit(f"The pack request failed: HTTP {code} {body}")
    return body
