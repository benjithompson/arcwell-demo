#!/usr/bin/env python3
"""Make and update the BlazeMeter test "arcwell-claims-surge" from claims-surge.yml.

Commands:
  create   find or make the project "Arcwell Health" and the test, then upload (as `upload`)
  upload   write the main file arcwell-claims-surge.yaml (claims-surge.yml plus the JMeter properties of the
           target), upload it, and set the load and the location. Run it again after the target changes.
  status   the test, its files, its load, and the last run
  run      start the test, wait for the end, print the result (uses BlazeMeter engine time)

The default target is the environment "drivelink" through the private location "bzm-usage-audit-kind": the
engine pod reaches the gateway at 172.26.0.1:18080 (the kind Docker network), so no tunnel is necessary.
For cloud engines, pass the public host of an environment with random secrets: --host <host> --port 443 --protocol https.

The test data key goes into the main file in BlazeMeter, so every member of the workspace can read it. The
default environment "drivelink" uses the dev key. Use a key of a demo environment only.

Credentials: env BLAZEMETER_API_KEY = path to a JSON file with "id" and "secret". Default: api-key.json in the
repository root. The script never prints the key. Standard library only.
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = next(d for d in [HERE, *HERE.parents] if (d / ".git").exists())
BZM = "https://a.blazemeter.com/api/v4"
ACCOUNT, WORKSPACE = 291446, 2194183  # "BlazeMeter SE Demo", "Ben T"
PROJECT_NAME, TEST_NAME, MAIN = "Arcwell Health", "arcwell-claims-surge", "arcwell-claims-surge.yaml"
OPL = "harbor-6ad4fcc1edae7c60ff0dc3f4"  # private location "bzm-usage-audit-kind" (kind cluster kind-bzm-opl-test)
LOAD = {"edi-batches": (5, "1m", "4m"), "portal-journeys": (20, "1m", "4m")}  # users, ramp-up, hold (as claims-surge.yml)


def auth():
    path = Path(os.environ.get("BLAZEMETER_API_KEY") or ROOT / "api-key.json")
    key = json.loads(path.read_text())
    return "Basic " + base64.b64encode(f"{key['id']}:{key['secret']}".encode()).decode()


def call(method, path, body=None, raw=None, ctype="application/json"):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(f"{BZM}{path}", data=data, method=method,
                                 headers={"Authorization": auth(), "Content-Type": ctype, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read() or b"{}").get("result")
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} -> {e.code}: {e.read().decode(errors='replace')[:800]}")


def test_data_key(env):
    out = subprocess.run([str(ROOT / "platform" / "bin" / "env"), "key", "--name", env], capture_output=True, text=True)
    key = out.stdout.strip().splitlines()[-1] if out.returncode == 0 and out.stdout.strip() else ""
    if not key:
        sys.exit(f"No test data key for the environment {env}.")
    return key


def main_file(a):
    props = {"gateway_protocol": a.protocol, "gateway_host": a.host, "gateway_port": a.port, "test_data_key": test_data_key(a.env)}
    head = (f"# Main file of the BlazeMeter test {TEST_NAME}. Made by bzm.py from claims-surge.yml. Do not commit:\n"
            "# it holds the target and the test data key.\n")
    tail = "\nmodules:\n  jmeter:\n    properties:\n" + "".join(f"      {k}: {json.dumps(str(v))}\n" for k, v in props.items())
    return head + (HERE / "claims-surge.yml").read_text() + tail


def multipart(name, content):
    b = uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n").encode() + content + f"\r\n--{b}--\r\n".encode()
    return body, f"multipart/form-data; boundary={b}"


def find(path, name):
    return next((x for x in call("GET", path) or [] if x["name"] == name), None)


def config():
    return {"type": "taurus", "filename": MAIN, "scriptType": "taurus", "testMode": "script", "executionType": "taurusCloud",
            "enableFailureCriteria": True, "designatedJmeterVersions": ["5.6.3"]}


def upload(tid, a):
    raw, ct = multipart(MAIN, main_file(a).encode())
    call("POST", f"/tests/{tid}/files", raw=raw, ctype=ct)
    loc = a.location
    execs = [{"executor": "jmeter", "scenario": s, "concurrency": u, "rampUp": r, "holdFor": h,
              "locations": {loc: u}, "locationsPercents": {loc: 100}} for s, (u, r, h) in LOAD.items()]
    call("PATCH", f"/tests/{tid}", {"configuration": config(), "overrideExecutions": execs})
    print(json.dumps({"testId": tid, "file": MAIN, "target": f"{a.protocol}://{a.host}:{a.port}", "environment": a.env,
                      "location": loc, "load": {s: {"users": u, "rampUp": r, "hold": h} for s, (u, r, h) in LOAD.items()}}, indent=1))


def cmd_create(a):
    project = find(f"/projects?workspaceId={WORKSPACE}&limit=200", PROJECT_NAME)
    if project is None:
        project = call("POST", "/projects", {"name": PROJECT_NAME, "workspaceId": WORKSPACE,
                                              "description": "Arcwell Health demo (demos/arcwell): load tests of the portal and the EDI claims"})
        print(f"project {PROJECT_NAME}: {project['id']} (created)")
    else:
        print(f"project {PROJECT_NAME}: {project['id']} (exists)")
    test = find(f"/tests?projectId={project['id']}&limit=200", TEST_NAME)
    if test is None:
        test = call("POST", "/tests", {"name": TEST_NAME, "projectId": project["id"], "configuration": config(),
                                        "description": "Clearinghouse 837P batches and provider portal journeys at Monday-morning volume. demos/arcwell/tests/performance"})
        print(f"test {TEST_NAME}: {test['id']} (created)")
    else:
        print(f"test {TEST_NAME}: {test['id']} (exists)")
    upload(test["id"], a)
    print(f"https://a.blazemeter.com/app/#/accounts/{ACCOUNT}/workspaces/{WORKSPACE}/projects/{project['id']}/tests/{test['id']}")


def the_test():
    project = find(f"/projects?workspaceId={WORKSPACE}&limit=200", PROJECT_NAME)
    test = project and find(f"/tests?projectId={project['id']}&limit=200", TEST_NAME)
    if not test:
        sys.exit("The test does not exist. Run 'create' first.")
    return project, test


def cmd_upload(a):
    upload(the_test()[1]["id"], a)


def cmd_status(a):
    project, test = the_test()
    files = [f["name"] for f in call("GET", f"/tests/{test['id']}/files") or []]
    last = (call("GET", f"/masters?testId={test['id']}&limit=1") or [None])[0]
    print(json.dumps({"project": [project["id"], project["name"]], "test": [test["id"], test["name"]], "files": files,
                      "load": test.get("overrideExecutions"),
                      "lastRun": last and {"id": last["id"], "status": last.get("reportStatus"), "ended": last.get("ended")}}, indent=1))


def cmd_run(a):
    _, test = the_test()
    master = call("POST", f"/tests/{test['id']}/start")["id"]
    print(f"started: https://a.blazemeter.com/app/#/masters/{master}")
    while True:
        st = call("GET", f"/masters/{master}/status")
        if st.get("status") == "ENDED":
            break
        time.sleep(20)
    m = call("GET", f"/masters/{master}")
    print(json.dumps({"master": master, "reportStatus": m.get("reportStatus"), "note": m.get("note")}, indent=1))
    for row in call("GET", f"/masters/{master}/reports/aggregatereport/data") or []:
        print(f"{row['labelName'][:45]:45} {row['samples']:6} samples  {row['errorsCount']:4} errors  avg {row['avgResponseTime']:7.0f} ms  "
              f"p90 {row['90line']:7.0f} ms")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("command", choices=["create", "upload", "status", "run"])
    ap.add_argument("--env", default="drivelink", help="environment that holds the test data key (default drivelink)")
    ap.add_argument("--host", default="172.26.0.1")
    ap.add_argument("--port", default="18080")
    ap.add_argument("--protocol", default="http")
    ap.add_argument("--location", default=OPL, help="BlazeMeter location id (default: the private location)")
    a = ap.parse_args()
    {"create": cmd_create, "upload": cmd_upload, "status": cmd_status, "run": cmd_run}[a.command](a)


if __name__ == "__main__":
    main()
