#!/usr/bin/env python3
"""Build and operate the Arcwell Health virtual services in BlazeMeter Service Virtualization.

Targets (--only, default all):
  portal-api       arcwell-portal-api        ARCWELL_PORTAL_API_VS_URL       the portal API /arcwell/api (portal-bff)
  payer            arcwell-payer-eligibility ARCWELL_PAYER_VS_URL            the health plan eligibility systems
  npi              arcwell-npi-registry      ARCWELL_NPI_VS_URL              the CMS NPI registry (NPPES)
  clearinghouse    arcwell-clearinghouse     ARCWELL_CLEARINGHOUSE_VS_URL    the EDI clearinghouse (277CA, 835)
  bank             arcwell-bank-ach          ARCWELL_BANK_VS_URL             the bank that sends the ACH payments
  clinical-review  arcwell-clinical-review   ARCWELL_CLINICAL_REVIEW_VS_URL  clinical-review-service (not built yet)

Commands:
  record    record the answers of the real portal API of a running environment into recorded/portal-api/
            (GATEWAY_URL, default http://localhost:18080). It only reads: no claim, no enrollment.
  plan      write transactions.json; no BlazeMeter call
  apply     plan, then for each target: find or make the service, sync the transactions by name, find or make
            the virtual service, assign the transactions, deploy (or configure), wait until it answers, and
            write the URL into secrets.properties (repository root). The URLs are not printed.
  status    service id, virtual service id, status, transactions
  stop      stop the virtual services (they keep no state)
  test      run the conformance suite (conformance/) against the URLs in secrets.properties
            (extra arguments go to pytest)

The partner answers follow the rules of arcwell-partner-sim (services/app/partner_sim.py), with the baseline
records of services/app/synth.py. The portal API answers are recordings of the real portal API.

Credentials: env BLAZEMETER_API_KEY = path to a JSON file with "id" and "secret" (Basic auth).
The default is api-key.json in the repository root. The script never prints the key or the endpoints.
Standard library only.
"""
import argparse
import base64
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = next(d for d in [HERE, *HERE.parents] if (d / ".git").exists())
SECRETS = ROOT / "secrets.properties"
RECORDED = HERE / "recorded" / "portal-api"
API = "https://mock.blazemeter.com/api/v1"
WORKSPACE = 2194183  # account "BlazeMeter SE Demo" (291446), workspace "Ben T"
PREFIX = "arcwell "
VS_SETTINGS = {  # BlazeMeter cloud, US East, HTTPS endpoint, no match -> 404 (as the DriveLink virtual services)
    "harborId": "5c544422c7dc9735767b23ce",
    "shipId": "5d3ccab3526ad28f53205574",
    "endpointPreference": "HTTPS",
    "noMatchingRequestPreference": "return404",
    "httpRunnerEnabled": True,
}
TARGETS = {
    "portal-api": ("arcwell-portal-api", "ARCWELL_PORTAL_API_VS_URL", "The Arcwell portal API /arcwell/api (portal-bff)"),
    "payer": ("arcwell-payer-eligibility", "ARCWELL_PAYER_VS_URL", "The health plan eligibility systems"),
    "npi": ("arcwell-npi-registry", "ARCWELL_NPI_VS_URL", "The CMS NPI registry (NPPES)"),
    "clearinghouse": ("arcwell-clearinghouse", "ARCWELL_CLEARINGHOUSE_VS_URL", "The EDI clearinghouse (277CA and 835 delivery)"),
    "bank": ("arcwell-bank-ach", "ARCWELL_BANK_VS_URL", "The bank that originates the ACH payments"),
    "clinical-review": ("arcwell-clinical-review", "ARCWELL_CLINICAL_REVIEW_VS_URL", "clinical-review-service (in development)"),
}

_spec = importlib.util.spec_from_file_location("arcwell_synth", HERE.parent / "services" / "app" / "synth.py")
synth = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(synth)

CID = "${#if request.headers.X-Correlation-Id}${request.headers.X-Correlation-Id}${/if}"
JS, PROBLEM = "application/json", "application/problem+json"
BASE_API = "/arcwell/api/v1"
PASSWORD = synth.PASSWORD
# The demo accounts of the portal. The virtual service gives each one a fixed session token.
ACCOUNTS = {
    "maria": ("maria.delgado@member.arcwell.test", "member"),
    "daniel": ("daniel.kim@member.arcwell.test", "member"),
    "robert": ("robert.hayes@member.arcwell.test", "member"),
    "harborview": ("frontdesk@harborview.provider.arcwell.test", "provider"),
    "northpark": ("admin@northpark.provider.arcwell.test", "provider"),
}
TOKEN = {k: f"vs-{k}-session" for k in ACCOUNTS}
LIST_MAX = 25  # claims kept in a recorded list (and recorded one by one)
REMIT_MAX = 10


class ApiError(Exception):
    pass


# ---------------------------------------------------------------- plan helpers

def rx(path):
    """Regex for one exact path, with an optional query string."""
    return "^" + re.escape(path) + r"(\?.*)?$"


def dumps(body):
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))


def T(name, method, url, *, body=None, status=200, ctype=JS, prio=5, headers=(), query=(), body_json=(), body_re=(),
      resp_headers=None, delay=(0, 0)):
    """One planned transaction. body is a template string or a JSON value. body_json: [[$.path, fn(arg)]] matchers;
    body_re: regular expressions on the raw body. delay = (lower, upper) ms, uniform."""
    text = "" if body is None else (body if isinstance(body, str) else dumps(body))
    text = text.replace('"correlationId":"rec-1"', f'"correlationId":"{CID}"')
    if "}}}" in text:  # SV breaks such a template without an error (see the DriveLink upstreams README)
        text = text.replace("}}}", "}} }")
    rh = {"Content-Type": ctype} if ctype and text else {}
    rh["X-Correlation-Id"] = CID
    rh.update(resp_headers or {})
    return {"name": PREFIX + name, "priority": prio,
            "request": {"method": method, "urlRegex": url,
                        "headers": [{"key": k, "matcher": m, "value": v} for k, m, v in headers],
                        "query": [{"key": k, "matcher": m, "value": v} for k, m, v in query],
                        "bodyJson": list(body_json), "bodyRegex": list(body_re)},
            "response": {"status": status, "headers": rh, "body": text, "delayMs": list(delay)}}


def problem(status, code, title, detail=""):
    return {"type": f"https://arcwell.test/problems/{code.lower().replace('_', '-')}", "title": title,
            "status": status, "code": code, "detail": detail or title, "correlationId": "rec-1"}


def scn(name):
    return [("X-Scenario", "equals", name)]


def down(api, label, paths=r"^/.*$", methods=("GET", "POST")):
    body = problem(503, "UNAVAILABLE", f"{label} is unavailable", f"Scenario {api}")
    return [T(f"{api} {m}", m, paths, body=body, status=503, ctype=PROBLEM, prio=1, headers=scn(api)) for m in methods]


def jp(path):
    return "${jsonPath request.body '" + path + "'}"


# ---------------------------------------------------------------- partner plans (rules of partner_sim.py)

BASELINE_SUBS = {m[1]: m for m in synth.BASELINE_MEMBERS}
NOT_BASELINE = "(?!(" + "|".join(BASELINE_SUBS) + ")$)"


def plan_payer():
    url = rx("/payer/v1/eligibility")
    sub = "$.subscriberId"
    year = "${now format='yyyy'}"
    dob = "${#if (jsonPath request.body '$.dateOfBirth')}" + jp("$.dateOfBirth") + "${else}1970-01-01${/if}"
    last = "${#if (jsonPath request.body '$.lastName')}${toJson (jsonPath request.body '$.lastName')}${else}\"Member\"${/if}"
    rules = []  # (name, body matchers, body)
    for s, m in BASELINE_SUBS.items():
        plan = next(p for p in synth.HEALTH_PLANS if p[4] == s[:3])
        rules.append((f"baseline {s}", [f"[[{sub}, equalTo({s})]]"], dumps({
            "payerId": plan[3], "healthPlan": plan[1], "subscriberId": s, "firstName": m[3], "lastName": m[4], "gender": m[5],
            "dateOfBirth": m[6], "zip": m[7], "status": "active" if m[9] == "active" else "terminated",
            "effectiveDate": "@YEAR@-01-01", "termDate": m[10]}).replace("@YEAR@", year)))
    for hp in synth.HEALTH_PLANS:
        pre = hp[4]
        for status, digit in (("terminated", "8"), ("active", "[0-7]")):
            term = "\"${now offset='-1 months' format='yyyy-MM'}-28\"" if status == "terminated" else "null"
            body = ('{"payerId":"%s","healthPlan":"%s","subscriberId":"%s","firstName":"Jordan","lastName":%s,"gender":"U",'
                    '"dateOfBirth":"%s","zip":"92101","status":"%s","effectiveDate":"%s-01-01","termDate":%s }'
                    % (hp[3], hp[1], jp(sub), last, dob, status, year, term))
            rules.append((f"{pre} {status}", [f"[[{sub}, matching({NOT_BASELINE}{pre}[0-9]*{digit})]]"], body))
    rules.append(("unknown subscriber", [f"[[{sub}, matching((?!(SHP|BMA|CCH)[0-9]*[0-8]$).*)]]"], None))
    out = []
    nf = problem(404, "SUBSCRIBER_NOT_FOUND", "No subscriber with this ID")
    for name, bj, body in rules:
        for slow in (False, True):
            kw = dict(prio=2, headers=scn("payer-slow"), delay=(3000, 5000)) if slow else dict(prio=3)
            label = ("payer-slow " if slow else "") + name
            if body is None:
                out.append(T(label, "POST", url, body=nf, status=404, ctype=PROBLEM, body_json=bj, **kw))
            else:
                out.append(T(label, "POST", url, body=body, body_json=bj, **kw))
    return out + down("payer-down", "The health plan eligibility system", methods=("POST",))


def npi_record(number, first, last, spec, line1, city, state, zipc):
    code, desc = {"chiropractic": ("111N00000X", "Chiropractor"), "physical_therapy": ("225100000X", "Physical Therapist"),
                  "acupuncture": ("171100000X", "Acupuncturist"), "massage_therapy": ("225700000X", "Massage Therapist")}[spec]
    return {"result_count": 1, "results": [{
        "number": number, "enumeration_type": "NPI-1", "created_epoch": "1420070400000",
        "basic": {"first_name": first.upper(), "last_name": last.upper(), "status": "A", "sole_proprietor": "NO",
                  "enumeration_date": "2015-01-01"},
        "taxonomies": [{"code": code, "desc": desc, "primary": True, "state": state, "license": f"{state}{number[-5:]}"}],
        "addresses": [{"address_purpose": "LOCATION", "address_1": line1.upper(), "city": city.upper(), "state": state,
                       "postal_code": zipc, "telephone_number": "619-555-0100"}]}]}


def plan_npi():
    url = rx("/npi/api/")
    out = []
    for b in synth.BASELINE_PROVIDERS:
        first, last = b[2].split(",")[0].split(" ", 1)
        out.append(T(f"npi {b[0]} {b[1]}", "GET", url, prio=3, query=[("number", "equals", b[0])],
                     body=npi_record(b[0], first, last, b[3], "100 Harbor Dr", "San Diego", "CA", b[6])))
    # Any other 10-digit number is a registered practitioner. provider-service checks the check digit before it asks.
    generic = npi_record("@N@", "Taylor", "Morgan", "chiropractic", "200 Park Blvd", "San Diego", "CA", "92101")
    out.append(T("npi any 10 digits", "GET", url, prio=5, query=[("number", "matches", r"^[0-9]{10}$")],
                 body=dumps(generic).replace("@N@", "${request.query.number}").replace("CA@N@", "CA${request.query.number}")))
    out.append(T("npi not registered", "GET", url, prio=9, body={"result_count": 0, "results": []}))
    out.append(T("npi-not-found", "GET", url, prio=1, headers=scn("npi-not-found"), body={"result_count": 0, "results": []}))
    return out


def plan_clearinghouse():
    partner = "${#if request.headers.X-Trading-Partner}${request.headers.X-Trading-Partner}${else}UNKNOWN${/if}"
    queued = {"mailboxId": "MBX-${randomValue length=10 type='ALPHANUMERIC' uppercase=true}", "status": "QUEUED", "partner": partner}
    return [
        T("277CA acknowledgment", "POST", rx("/clearinghouse/v1/acknowledgments"), status=202, body=queued),
        T("835 remittance", "POST", rx("/clearinghouse/v1/era"), status=202, body=queued, prio=5, body_re=[r"(?s).*ST\*835.*"]),
        T("835 not an 835", "POST", rx("/clearinghouse/v1/era"), status=400, ctype=PROBLEM, prio=9,
          body=problem(400, "X12_INVALID", "Expected an 835 transaction")),
        T("mailbox", "GET", r"^/clearinghouse/v1/mailbox/[^/?]+(\?.*)?$",
          body={"partner": "${request.path.[3]}", "items": []}),
    ] + down("clearinghouse-down", "The clearinghouse", paths=r"^/clearinghouse/v1/(acknowledgments|era)(\?.*)?$", methods=("POST",))


def plan_bank():
    url = rx("/bank/ach/v1/credits")
    ok = ('{"achId":"ACH${randomValue length=12 type=\'ALPHANUMERIC\' uppercase=true}",'
          '"traceNumber":"0110000${randomValue length=8 type=\'NUMERIC\'}","status":"ACCEPTED",'
          '"settlementDate":"${now offset=\'1 days\' format=\'yyyy-MM-dd\'}","amountCents":' + jp("$.amountCents") + " }")
    return [
        T("ACH credit", "POST", url, status=201, body=ok, prio=5),
        T("ACH amount not positive", "POST", url, status=422, ctype=PROBLEM, prio=3, body_json=["[[$.amountCents, matching((0|-.*))]]"],
          body=problem(422, "ACH_INVALID_AMOUNT", "The amount must be positive")),
        T("bank-reject", "POST", url, status=422, ctype=PROBLEM, prio=1, headers=scn("bank-reject"),
          body=problem(422, "ACH_RETURN_R03", "No account / unable to locate account", "Return code R03")),
    ]


def plan_clinical_review():
    url = rx("/clinical-review/v1/reviews")
    rid = "MNR-${randomValue length=8 type='ALPHANUMERIC' uppercase=true}"
    denied = {"reviewId": rid, "decision": "denied", "rationale": "No measurable functional improvement in the last 6 visits",
              "model": "msk-review-0.3", "confidence": 0.91}
    pended = {"reviewId": rid, "decision": "pended", "rationale": "Outcome scores are missing. A licensed clinician must review the notes.",
              "model": "msk-review-0.3", "confidence": 0.58}
    approved = {"reviewId": rid, "decision": "approved", "rationale": "Functional improvement documented. The next 6 visits are approved.",
                "approvedVisits": 6, "model": "msk-review-0.3", "confidence": 0.87}
    return [
        T("review approved", "POST", url, status=201, body=approved, prio=6),
        T("review visit 19 or later", "POST", url, status=201, body=denied, prio=3,
          body_json=["[[$.visitNumber, matching((19|[2-9][0-9]|[1-9][0-9]{2,}))]]"]),
        T("review headache after visit 10", "POST", url, status=201, body=pended, prio=4,
          body_json=["[[$.visitNumber, matching(1[1-8])]]"], body_re=[r"(?s).*G44\.209.*"]),
        T("review-deny", "POST", url, status=201, body=denied, prio=1, headers=scn("review-deny")),
        T("review-pend", "POST", url, status=201, body=pended, prio=1, headers=scn("review-pend")),
    ] + down("review-down", "clinical-review-service", methods=("POST",))


# ---------------------------------------------------------------- portal API (recorded)

def rec(name):
    return json.loads((RECORDED / f"{name}.json").read_text())


def rec_names(prefix):
    return sorted(p.stem for p in RECORDED.glob(f"{prefix}*.json"))


def RT(name, method, path_re, r, *, prio=5, headers=(), query=(), body_json=(), body=None, status=None):
    return T(name, method, path_re, body=r["body"] if body is None else body, status=status or r["status"],
             ctype=r["contentType"], prio=prio, headers=headers, query=query, body_json=body_json)


def auth(k):
    return [("Authorization", "equals", f"Bearer {TOKEN[k]}")]


def plan_portal_api():
    if not RECORDED.is_dir():
        sys.exit("recorded/portal-api/ is missing. Run 'build.py record' against a running environment first.")
    A = BASE_API
    out = [
        T("health", "GET", rx(f"{A}/health"), body={"status": "ok", "backend": "virtual (arcwell-portal-api)"}),
        RT("reference", "GET", rx(f"{A}/reference"), rec("reference")),
        RT("sign in refused", "POST", rx(f"{A}/session"), rec("signin-401"), prio=8),
    ]
    for k, (email, role) in ACCOUNTS.items():
        r = rec(f"signin-{k}")
        out.append(RT(f"sign in {k}", "POST", rx(f"{A}/session"), r, body=r["body"] | {"token": TOKEN[k]},
                      body_json=[f"[[$.email, equalTo({email})]]", f"[[$.password, equalTo({PASSWORD})]]"]))
        out.append(RT(f"me {k}", "GET", rx(f"{A}/me"), rec(f"{k}-me"), headers=auth(k)))
    for k in ("maria", "daniel", "robert"):
        h = auth(k)
        out.append(RT(f"{k} overview", "GET", rx(f"{A}/member/overview"), rec(f"{k}-overview"), headers=h))
        claims = rec(f"{k}-claims")
        out.append(RT(f"{k} claims", "GET", rx(f"{A}/member/claims"), claims, headers=h))
        for c in claims["body"]["claims"]:
            out.append(RT(f"{k} eob {c['id']}", "GET", rx(f"{A}/member/claims/{c['id']}"), rec(f"{k}-eob-{c['id']}"), headers=h))
        out.append(RT(f"{k} centers", "GET", rx(f"{A}/fitness/centers"), rec(f"{k}-centers"), headers=h, prio=6))
        for n in rec_names(f"{k}-centers-zip-"):
            z = n.rsplit("-", 1)[1]
            out.append(RT(f"{k} centers zip {z}", "GET", rx(f"{A}/fitness/centers"), rec(n), headers=h, query=[("zip", "equals", z)]))
        out.append(RT(f"{k} providers", "GET", rx(f"{A}/providers"), rec(f"{k}-providers"), headers=h, prio=6))
        for spec in synth.SERVICE_TYPES:
            out.append(RT(f"{k} providers {spec}", "GET", rx(f"{A}/providers"), rec(f"{k}-providers-{spec}"), headers=h,
                          query=[("specialty", "equals", spec)]))
        ov = rec(f"{k}-overview")["body"]
        enr = ((ov.get("benefits") or {}).get("fitness") or {}).get("enrollment")
        if enr:
            out.append(T(f"{k} fitness enrollment", "POST", rx(f"{A}/fitness/enrollment"), headers=h,
                         body=dumps(enr | {"center_id": "@C@"}).replace('"@C@"', "${toJson (jsonPath request.body '$.centerId')}")))
            out.append(T(f"{k} fitness checkin", "POST", rx(f"{A}/fitness/checkins"), headers=h,
                         body=enr | {"checkins": (enr.get("checkins") or 0) + 1, "last_checkin": "${now}"}))
        else:
            out.append(T(f"{k} fitness enrollment", "POST", rx(f"{A}/fitness/enrollment"), headers=h, status=409, ctype=PROBLEM,
                         body=problem(409, "NOT_ELIGIBLE", "The plan of this member has no fitness program")))
        out.append(T(f"{k} not a provider", "GET", r"^/arcwell/api/v1/provider/.*$", headers=h, status=403, ctype=PROBLEM, prio=8,
                     body=problem(403, "FORBIDDEN", "This page is for provider accounts")))
        out.append(T(f"{k} eob unknown", "GET", r"^/arcwell/api/v1/member/claims/[^/?]+(\?.*)?$", headers=h, status=404,
                     ctype=PROBLEM, prio=8, body=problem(404, "CLAIM_NOT_FOUND", "No claim with this ID")))
    ref = rec("reference")["body"]
    fees = {p["cpt"]: p for p in ref["procedures"]}
    for k in ("harborview", "northpark"):
        h = auth(k)
        ov = rec(f"{k}-overview")
        prov = ov["body"]["provider"]
        out.append(RT(f"{k} overview", "GET", rx(f"{A}/provider/overview"), ov, headers=h))
        claims = rec(f"{k}-claims")
        out.append(RT(f"{k} claims", "GET", rx(f"{A}/provider/claims"), claims, headers=h))
        for c in claims["body"]["claims"]:
            out.append(RT(f"{k} claim {c['id']}", "GET", rx(f"{A}/provider/claims/{c['id']}"), rec(f"{k}-claim-{c['id']}"), headers=h))
        rem = rec(f"{k}-remittances")
        out.append(RT(f"{k} remittances", "GET", rx(f"{A}/provider/remittances"), rem, headers=h))
        for p in rem["body"]["remittances"]:
            out.append(RT(f"{k} remittance {p['id']}", "GET", rx(f"{A}/provider/remittances/{p['id']}"), rec(f"{k}-remit-{p['id']}"), headers=h))
        for n in rec_names(f"{k}-elig-"):
            mid = n.rsplit("-", 1)[1]
            prio = 7 if mid == "unknown" else 5
            bj = [] if mid == "unknown" else [f"[[$.memberId, matching((?i){re.escape(mid)})]]"]
            out.append(RT(f"{k} eligibility {mid}", "POST", rx(f"{A}/provider/eligibility"), rec(n), headers=h, prio=prio, body_json=bj))
        out += claim_submits(k, prov, fees)
        out.append(T(f"{k} not a member", "GET", r"^/arcwell/api/v1/(member|fitness)/.*$", headers=h, status=403, ctype=PROBLEM, prio=8,
                     body=problem(403, "FORBIDDEN", "This page is for member accounts")))
        for path, code, title in (("claims", "CLAIM_NOT_FOUND", "No claim with this ID"), ("remittances", "PAYMENT_NOT_FOUND", "No payment with this ID")):
            out.append(T(f"{k} {path} unknown", "GET", rf"^/arcwell/api/v1/provider/{path}/[^/?]+(\?.*)?$", headers=h, status=404,
                         ctype=PROBLEM, prio=8, body=problem(404, code, title)))
    # No token, or a token that the virtual service does not know: 401, as portal-bff.
    s401 = rec("session-401")
    out += [RT(f"no session {m}", m, r"^/arcwell/api/v1/(me|member|provider|providers|fitness)(/.*)?(\?.*)?$", s401, prio=9) for m in ("GET", "POST")]
    out += down("portal-api-unavailable", "The portal API", paths=r"^/arcwell/api/v1/(?!health).*$")
    return out


def claim_submits(k, prov, fees):
    """POST /provider/claims: the decision of claims-service, by rule. The virtual service keeps no claims and
    counts no visits: every claim of an eligible member is visit 1 and is approved."""
    A, h = BASE_API, auth(k)
    url = rx(f"{A}/provider/claims")
    names = {m[0]: (m[3], m[4]) for m in synth.BASELINE_MEMBERS}
    plan_of = {m[0]: next(b for b in synth.BENEFIT_PLANS if b[0] == m[2]) for m in synth.BASELINE_MEMBERS}
    cid = "CLM${now format='yyMMdd'}${randomValue length=6 type='NUMERIC'}"
    member = "${toJson (jsonPath request.body '$.memberId')}"
    sdate = jp("$.serviceDate")
    dx = "${jsonPath request.body '$.diagnoses[0]'}"
    practice = prov.get("practice", "")
    spec = prov.get("specialty", "chiropractic")
    head = {"id": "@ID@", "pcn": "@ID@", "source": "portal", "file_id": None, "member_id": "@MEMBER@", "npi": prov.get("npi"),
            "practice": practice, "service_type": spec, "service_date": "@DATE@", "diagnoses": ["@DX@"],
            "review_id": None, "payment_id": None, "paid_date": None, "created_at": "${now}", "adjudicated_at": "${now}"}

    def fill(d):
        return (dumps(d).replace('"@MEMBER@"', member).replace("@ID@", cid).replace("@DATE@", sdate).replace("@DX@", dx))

    out = []
    if prov.get("network_status") != "in_network":
        d = head | {"member_first": "", "member_last": "", "lines": [], "charge": 0, "allowed": 0, "paid": 0, "patient_resp": 0,
                    "status": "DENIED", "carc": "242", "reason": synth.CARC["242"],
                    "steps": [{"check": "Provider", "detail": f"{practice} is not in the network", "result": "fail", "dependency": "provider-service"}]}
        return [T(f"{k} claim out of network", "POST", url, status=201, headers=h, body=fill(d))]
    mids = list(names) + ["other"]
    for mid in mids:
        first, last = names.get(mid, ("", ""))
        bj_member = [f"[[$.memberId, matching((?i){mid})]]"] if mid != "other" else []
        prio_m = 4 if mid != "other" else 6
        if mid != "other" and next(m for m in synth.BASELINE_MEMBERS if m[0] == mid)[9] != "active":
            d = head | {"member_first": first, "member_last": last, "lines": [], "charge": 0, "allowed": 0, "paid": 0, "patient_resp": 0,
                        "status": "DENIED", "carc": "27", "reason": synth.CARC["27"],
                        "steps": [{"check": "Provider", "detail": f"{practice} is in network", "result": "pass", "dependency": "provider-service"},
                                  {"check": "Coding", "detail": "The codes are valid", "result": "pass", "dependency": ""},
                                  {"check": "Eligibility", "detail": "Coverage is not active on the date of service", "result": "fail",
                                   "dependency": "member-service"}]}
            out.append(T(f"{k} claim {mid} coverage ended", "POST", url, status=201, headers=h, prio=3, body_json=bj_member, body=fill(d)))
            continue
        bp = plan_of.get(mid)
        copay = bp[7] if bp else 2000
        plan_txt = f"{bp[2]}" if bp else "The member's plan"
        for cpt, p in fees.items():
            if spec not in p["serviceTypes"]:
                continue
            fee, charge = p["fee"], p["fee"] + 1500
            resp_ = min(copay, fee)
            d = head | {"member_first": first, "member_last": last,
                        "lines": [{"cpt": cpt, "description": p["description"], "units": 1, "charge": charge, "allowed": fee, "paid": fee - resp_,
                                   "adjustments": [{"carc": "45", "group": "CO", "amount": charge - fee}] + ([{"carc": "3", "group": "PR", "amount": resp_}] if resp_ else [])}],
                        "charge": charge, "allowed": fee, "paid": fee - resp_, "patient_resp": resp_, "status": "ADJUDICATED", "carc": None, "reason": "",
                        "steps": [{"check": "Provider", "detail": f"{practice} is in network", "result": "pass", "dependency": "provider-service"},
                                  {"check": "Coding", "detail": f"1 line(s), ICD-10 {dx}", "result": "pass", "dependency": ""},
                                  {"check": "Eligibility", "detail": f"{plan_txt} · source: virtual service", "result": "pass", "dependency": "member-service"},
                                  {"check": "Visit limit", "detail": "Visit within the yearly limit", "result": "pass", "dependency": ""},
                                  {"check": "Pricing", "detail": f"Allowed ${fee / 100:.2f} (fee schedule), copay ${resp_ / 100:.2f}, plan pays ${(fee - resp_) / 100:.2f}",
                                   "result": "pass", "dependency": ""}]}
            out.append(T(f"{k} claim {mid} {cpt}", "POST", url, status=201, headers=h, prio=prio_m,
                         body_json=bj_member + [f"[[$.lines[0].cpt, equalTo({cpt})]]"], body=fill(d)))
    return out


PLANS = {"portal-api": plan_portal_api, "payer": plan_payer, "npi": plan_npi, "clearinghouse": plan_clearinghouse,
         "bank": plan_bank, "clinical-review": plan_clinical_review}


def check_plan(target, txns):
    names = [t["name"] for t in txns]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        sys.exit(f"{target}: duplicate transaction names: {sorted(dup)[:5]}")
    for t in txns:
        re.compile(t["request"]["urlRegex"].replace("(?i)", ""))
        if not 1 <= t["priority"] <= 10:
            sys.exit(f"{target}: priority out of range in {t['name']}")


# ---------------------------------------------------------------- record (portal API)

def http_json(method, url, body=None, token=None):
    headers = {"Accept": JS, "X-Correlation-Id": "rec-1"}
    if body is not None:
        headers["Content-Type"] = JS
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return {"status": r.status, "contentType": r.headers.get("content-type", JS).split(";")[0], "body": json.loads(r.read() or b"null")}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "contentType": (e.headers.get("content-type") or JS).split(";")[0], "body": json.loads(e.read() or b"null")}


def cmd_record():
    gw = os.environ.get("GATEWAY_URL", "http://localhost:18080").rstrip("/")
    A = gw + BASE_API
    RECORDED.mkdir(parents=True, exist_ok=True)
    for old in RECORDED.glob("*.json"):
        old.unlink()
    n = 0

    def save(name, r):
        nonlocal n
        if r["status"] >= 500:
            sys.exit(f"{name}: HTTP {r['status']} from the environment. Is Arcwell on and healthy?")
        (RECORDED / f"{name}.json").write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n")
        n += 1
        return r

    save("reference", http_json("GET", f"{A}/reference"))
    save("signin-401", http_json("POST", f"{A}/session", {"email": ACCOUNTS["maria"][0], "password": "wrong", "role": "member"}))
    save("session-401", http_json("GET", f"{A}/member/overview"))
    tokens = {}
    for k, (email, role) in ACCOUNTS.items():
        r = save(f"signin-{k}", http_json("POST", f"{A}/session", {"email": email, "password": PASSWORD, "role": role}))
        tokens[k] = r["body"]["token"]
        r["body"]["token"] = TOKEN[k]
        save(f"signin-{k}", r)
        me = http_json("GET", f"{A}/me", token=tokens[k])
        me["body"] |= {"iat": 1795219200, "exp": 1893456000}
        save(f"{k}-me", me)
    for k in ("maria", "daniel", "robert"):
        t = tokens[k]
        ov = save(f"{k}-overview", http_json("GET", f"{A}/member/overview", token=t))
        cl = http_json("GET", f"{A}/member/claims", token=t)
        cl["body"]["claims"] = cl["body"]["claims"][:LIST_MAX]
        save(f"{k}-claims", cl)
        for c in cl["body"]["claims"]:
            save(f"{k}-eob-{c['id']}", http_json("GET", f"{A}/member/claims/{c['id']}", token=t))
        save(f"{k}-centers", http_json("GET", f"{A}/fitness/centers", token=t))
        z = (ov["body"].get("member") or {}).get("zip")
        if z:
            save(f"{k}-centers-zip-{z}", http_json("GET", f"{A}/fitness/centers?zip={z}", token=t))
        save(f"{k}-providers", http_json("GET", f"{A}/providers", token=t))
        for spec in synth.SERVICE_TYPES:
            save(f"{k}-providers-{spec}", http_json("GET", f"{A}/providers?specialty={spec}", token=t))
    for k in ("harborview", "northpark"):
        t = tokens[k]
        ov = http_json("GET", f"{A}/provider/overview", token=t)
        save(f"{k}-overview", ov)
        cl = http_json("GET", f"{A}/provider/claims", token=t)
        cl["body"]["claims"] = cl["body"]["claims"][:LIST_MAX]
        save(f"{k}-claims", cl)
        for c in cl["body"]["claims"]:
            save(f"{k}-claim-{c['id']}", http_json("GET", f"{A}/provider/claims/{c['id']}", token=t))
        rem = http_json("GET", f"{A}/provider/remittances", token=t)
        rem["body"]["remittances"] = rem["body"]["remittances"][:REMIT_MAX]
        save(f"{k}-remittances", rem)
        for p in rem["body"]["remittances"]:
            save(f"{k}-remit-{p['id']}", http_json("GET", f"{A}/provider/remittances/{p['id']}", token=t))
        for m in synth.BASELINE_MEMBERS:
            save(f"{k}-elig-{m[0]}", http_json("POST", f"{A}/provider/eligibility", {"memberId": m[0], "lastName": m[4], "dateOfBirth": m[6]}, token=t))
        save(f"{k}-elig-unknown", http_json("POST", f"{A}/provider/eligibility", {"memberId": "AW999999999", "lastName": "Nobody"}, token=t))
    blob = "".join(p.read_text() for p in RECORDED.glob("*.json"))
    if any(tok in blob for tok in tokens.values()):
        sys.exit("A real session token is in a recording. Stop.")
    print(f"Recorded {n} answers from {gw} into {RECORDED.relative_to(ROOT)}")


# ---------------------------------------------------------------- REST

_AUTH = None


def auth_header():
    global _AUTH
    if _AUTH is None:
        path = Path(os.environ.get("BLAZEMETER_API_KEY") or ROOT / "api-key.json")
        if not path.is_file():
            sys.exit("BLAZEMETER_API_KEY must be the path to a JSON file with 'id' and 'secret'.")
        key = json.loads(path.read_text())
        _AUTH = "Basic " + base64.b64encode(f"{key['id']}:{key['secret']}".encode()).decode()
    return _AUTH


def call(method, path, body=None, retries=5):
    url = path if path.startswith("http") else f"{API}/workspaces/{WORKSPACE}{path}"
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": auth_header(), "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                payload = resp.read()
            time.sleep(0.1)
            return json.loads(payload) if payload else None
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            if (e.code == 429 or e.code >= 500) and attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise ApiError(f"{method} {url.split('?')[0]} -> {e.code}: {text[:1500]}") from None
        except urllib.error.URLError as e:
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise ApiError(f"{method} {url.split('?')[0]} -> {e.reason}") from None


def paged(path, limit=100):
    out, skip = [], 0
    sep = "&" if "?" in path else "?"
    while True:
        page = call("GET", f"{path}{sep}skip={skip}&limit={limit}")
        result = page.get("result") or []
        out += result
        skip += len(result)
        if not result or skip >= (page.get("total") or 0):
            return out


def b64(s):
    return base64.b64encode(s.encode()).decode()


def dsl(t):
    resp, req = t["response"], t["request"]
    ctype = resp["headers"].get("Content-Type") or ""
    body = [{"key": "body", "matcherName": "matches_json", "matchingValue": b64(v), "optional": False} for v in req["bodyJson"]]
    body += [{"key": "body", "matcherName": "matches", "matchingValue": b64(v), "optional": False} for v in req.get("bodyRegex", [])]
    return {
        "type": "HTTP",
        "priority": t["priority"],
        "requestDsl": {
            "method": req["method"],
            "url": {"key": "url", "matcherName": "matches_url", "matchingValue": req["urlRegex"], "optional": False},
            "headers": [{"key": h["key"], "matcherName": h["matcher"], "matchingValue": h["value"], "optional": False} for h in req["headers"]],
            "queryParams": [{"key": q["key"], "matcherName": q["matcher"], "matchingValue": q["value"], "optional": False} for q in req.get("query", [])],
            "cookies": [],
            "body": body,
        },
        "responseDsl": {
            "binary": False,
            "status": resp["status"],
            "statusMessage": HTTPStatus(resp["status"]).phrase,
            "headers": [{"name": k, "value": v} for k, v in resp["headers"].items()],
            "contentType": "json" if "json" in ctype else "text",
            "charset": "UTF-8",
            "content": b64(resp["body"]),
            "responseDelay": {"type": "uniform", "lower": resp["delayMs"][0], "upper": resp["delayMs"][1]},
        },
    }


def fingerprint(d):
    req, resp = d.get("requestDsl") or {}, d.get("responseDsl") or {}
    return json.dumps({
        "priority": d.get("priority"), "method": req.get("method"),
        "url": [(req.get("url") or {}).get(k) for k in ("matcherName", "matchingValue")],
        "headers": [[h.get("key"), h.get("matcherName"), h.get("matchingValue")] for h in req.get("headers") or []],
        "query": [[h.get("key"), h.get("matcherName"), h.get("matchingValue")] for h in req.get("queryParams") or []],
        "body": [[b.get("matcherName"), b.get("matchingValue")] for b in req.get("body") or []],
        "status": resp.get("status"),
        "respHeaders": [[h.get("name"), h.get("value")] for h in resp.get("headers") or []],
        "content": resp.get("content") or "",
        "delay": [(resp.get("responseDelay") or {}).get(k) or 0 for k in ("lower", "upper")],
    }, sort_keys=True)


def find_service(name):
    return next((s for s in paged(f"/services?name={name}") if s["name"] == name), None)


def find_vs(name):
    return next((v for v in paged(f"/service-mocks?name={name}") if v["name"] == name), None)


def wait_tracking(tracking):
    uuid = tracking["trackingId"]
    for _ in range(120):
        t = call("GET", f"{API}/trackings/{uuid}")["result"]
        if t["status"] in ("FINISHED", "FAILED"):
            if t["status"] == "FAILED" or t.get("errors"):
                raise ApiError(f"tracking {t['status']}: {t.get('errors')}")
            return t
        time.sleep(5)
    raise ApiError("tracking did not finish")


def wait_running(vs_id):
    for _ in range(120):
        vs = call("GET", f"/service-mocks/{vs_id}")["result"]
        if vs["status"] == "RUNNING":
            return vs
        if vs["status"] == "FAILED":
            raise ApiError(f"virtual service {vs_id} FAILED")
        time.sleep(5)
    raise ApiError(f"virtual service {vs_id} is not RUNNING")


def wait_answers(url):
    """After RUNNING, the endpoint can answer 503 for some seconds (DriveLink upstreams README)."""
    for _ in range(36):
        try:
            urllib.request.urlopen(urllib.request.Request(url + "/sv-ready-check", method="GET"), timeout=30)
            return
        except urllib.error.HTTPError as e:
            if e.code != 503:
                return
        except urllib.error.URLError:
            pass
        time.sleep(5)


def write_secret(key, value):
    lines = SECRETS.read_text().splitlines() if SECRETS.exists() else []
    lines = [ln for ln in lines if not ln.startswith(f"{key}=")] + [f"{key}={value}"]
    SECRETS.write_text("\n".join(lines) + "\n")


def read_secret(key):
    if SECRETS.exists():
        for line in SECRETS.read_text().splitlines():
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip()
    return None


def apply_target(target, txns):
    name, secret, what = TARGETS[target]
    service = find_service(name)
    if service is None:
        service = call("POST", "/services", {"name": name, "description": f"Arcwell Health: {what} (demos/arcwell/virtual-services/build.py)"})["result"]
        print(f"[{target}] service {name}: {service['id']} (created)")
    else:
        print(f"[{target}] service {name}: {service['id']} (exists)")
    sid = service["id"]
    existing = {t["name"]: t for t in paged(f"/transactions?serviceId={sid}") if t["name"].startswith(PREFIX)}
    ids, create, updated = {}, [], 0
    for t in txns:
        body = {"name": t["name"], "type": "HTTP", "serviceId": sid, "tags": ["arcwell"],
                "description": "build.py (demos/arcwell/virtual-services)", "dsl": dsl(t)}
        old = existing.get(t["name"])
        if old is None:
            create.append(body)
            continue
        ids[t["name"]] = old["id"]
        if fingerprint(old["dsl"]) != fingerprint(body["dsl"]):
            call("PUT", f"/transactions/{old['id']}", dict(body, id=old["id"]))
            updated += 1
    for i in range(0, len(create), 25):
        for t in call("POST", f"/transactions?serviceId={sid}", {"transactions": create[i:i + 25]})["result"]:
            ids[t["name"]] = t["id"]
    stale = [t["id"] for n, t in existing.items() if n not in ids]
    print(f"[{target}] transactions: {len(create)} created, {updated} updated, {len(txns) - len(create) - updated} unchanged, {len(stale)} stale")
    assignments = {ids[t["name"]]: t["priority"] for t in txns}
    wanted = sorted(({"txnId": i, "priority": p} for i, p in assignments.items()), key=lambda a: a["txnId"])
    vs = find_vs(name)
    changed = bool(create or updated or stale)
    if vs is None:
        vs = call("POST", "/service-mocks", dict(VS_SETTINGS, name=name, serviceId=sid, type="TRANSACTIONAL",
                                                  description=f"Arcwell Health: {what}", mockServiceTransactions=wanted))["result"]
        print(f"[{target}] virtual service {name}: {vs['id']} (created)")
        changed = True
    else:
        vs = call("GET", f"/service-mocks/{vs['id']}")["result"]
        current = {a["txnId"]: a["priority"] for a in vs.get("mockServiceTransactions") or []}
        if current != assignments:
            vs = call("PATCH", f"/service-mocks/{vs['id']}", {"mockServiceTransactions": wanted})["result"]
            changed = True
        print(f"[{target}] virtual service {name}: {vs['id']} (exists, {vs['status']})")
    vs = call("GET", f"/service-mocks/{vs['id']}")["result"]
    current = {a["txnId"]: a["priority"] for a in vs.get("mockServiceTransactions") or []}
    for txn_id, prio in assignments.items():
        if txn_id not in current:
            raise ApiError(f"transaction {txn_id} is not assigned")
        if current[txn_id] != prio:
            call("PATCH", f"/service-mocks/{vs['id']}/transactions/{txn_id}", {"priority": prio})
            changed = True
    for txn_id in stale:
        call("DELETE", f"/transactions/{txn_id}")
    if vs["status"] == "RUNNING" and changed:
        print(f"[{target}] configuring ...")
        wait_tracking(call("GET", f"/service-mocks/{vs['id']}/configure")["result"])
    elif vs["status"] != "RUNNING":
        print(f"[{target}] deploying ...")
        wait_tracking(call("GET", f"/service-mocks/{vs['id']}/deploy")["result"])
    vs = wait_running(vs["id"])
    endpoint = next(e["endpoint"] for e in vs["endpoints"] if e.get("runnerSubType") == "HTTPS").rstrip("/")
    wait_answers(endpoint)
    write_secret(secret, endpoint)
    print(f"[{target}] RUNNING: service {sid}, virtual service {vs['id']}, {len(txns)} transactions. Wrote {secret} (not printed).")


# ---------------------------------------------------------------- commands

def cmd_plan(only):
    plans = {}
    for target in only:
        txns = PLANS[target]()
        check_plan(target, txns)
        plans[target] = txns
    out = {t: {"service": TARGETS[t][0], "secret": TARGETS[t][1], "transactions": plans[t]} for t in plans}
    if set(only) == set(TARGETS):
        (HERE / "transactions.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
        print("Wrote transactions.json")
    for target, txns in plans.items():
        print(f"{target}: {len(txns)} transactions")
    return plans


def cmd_apply(only):
    plans = cmd_plan(list(TARGETS))
    for target in only:
        apply_target(target, plans[target])


def cmd_status(only):
    for target in only:
        name, secret, _ = TARGETS[target]
        s, v = find_service(name), find_vs(name)
        n = len(paged(f"/transactions?serviceId={s['id']}")) if s else 0
        print(f"{target:16} service {s['id'] if s else '-':>8}  vs {v['id'] if v else '-':>8}  {v['status'] if v else 'none':12} "
              f"{n:3} transactions  {secret} {'set' if read_secret(secret) else 'not set'}")


def cmd_stop(only):
    for target in only:
        v = find_vs(TARGETS[target][0])
        if v and v["status"] == "RUNNING":
            wait_tracking(call("GET", f"/service-mocks/{v['id']}/stop")["result"])
            print(f"{target}: stopped")
        else:
            print(f"{target}: {v['status'] if v else 'none'}")


def cmd_test(pytest_args):
    env = dict(os.environ, TARGET_KIND="virtual")
    for target, (_, secret, _) in TARGETS.items():
        url = read_secret(secret)
        if url:
            env[target.upper().replace("-", "_") + "_URL"] = url
    return subprocess.call([sys.executable, "-m", "pytest", str(HERE / "conformance"), *pytest_args], env=env)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("command", choices=["record", "plan", "apply", "status", "stop", "test"])
    ap.add_argument("--only", action="append", choices=list(TARGETS), help="one target (repeat for more)")
    args, rest = ap.parse_known_args()
    only = args.only or list(TARGETS)
    try:
        if args.command == "record":
            cmd_record()
        elif args.command == "plan":
            cmd_plan(only)
        elif args.command == "apply":
            cmd_apply(only)
        elif args.command == "status":
            cmd_status(only)
        elif args.command == "stop":
            cmd_stop(only)
        elif args.command == "test":
            sys.exit(cmd_test(rest))
    except ApiError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
