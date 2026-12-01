"""portal-bff: the Arcwell web portal (members and providers) and its API.

Owner: Arcwell Digital team. The gateway routes /arcwell/ here. The web app (demos/arcwell/portal) calls
/arcwell/api/v1 on the same origin; the gateway can send that prefix to the BlazeMeter virtual service
arcwell-portal-api instead (seam "Portal API"), so the web app can be tested without the services.
Depends on: member-service, provider-service, claims-service, payments-service.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import synth
from .common import Http, Problem, env, issue_token, make_app, read_token

MEMBER = env("MEMBER_URL", "http://arcwell-member:8080")
PROVIDER = env("PROVIDER_URL", "http://arcwell-provider:8080")
CLAIMS = env("CLAIMS_URL", "http://arcwell-claims:8080")
PAYMENTS = env("PAYMENTS_URL", "http://arcwell-payments:8080")
STATIC = Path(env("PORTAL_DIR", str(Path(__file__).resolve().parents[1] / "portal")))
if not STATIC.is_dir():
    STATIC = Path(__file__).resolve().parents[2] / "portal"

app = make_app("arcwell portal-bff")
http = Http()
API = "/arcwell/api/v1"


async def get(url: str, dep: str, **params) -> dict:
    r = await http.call("GET", url, dep, params={k: v for k, v in params.items() if v not in (None, "")}, ok404=True)
    if r.status_code >= 400:
        body = r.json() if r.headers.get("content-type", "").startswith("application/") else {}
        raise Problem(r.status_code, body.get("code", "DEPENDENCY_ERROR"), body.get("title", f"{dep} answered HTTP {r.status_code}"))
    return r.json()


async def post(url: str, dep: str, body: dict) -> dict:
    r = await http.call("POST", url, dep, json_body=body, ok404=True)
    data = r.json() if r.content else {}
    if r.status_code >= 400:
        raise Problem(r.status_code, data.get("code", "DEPENDENCY_ERROR"), data.get("title", f"{dep} answered HTTP {r.status_code}"),
                      data.get("detail", ""), {k: v for k, v in data.items() if k in ("errors", "pcn", "dependency")})
    return data


# --- session --------------------------------------------------------------------------------------


class SignIn(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    password: str = Field(..., min_length=1, max_length=200)
    role: str = "member"


@app.post(f"{API}/session")
async def sign_in(body: SignIn):
    if body.role == "provider":
        p = await post(f"{PROVIDER}/v1/auth/verify", "provider-service", {"email": body.email, "password": body.password})
        token = issue_token(p["npi"], "provider", p["practice"], npi=p["npi"])
        return {"token": token, "role": "provider", "name": p["practice"], "npi": p["npi"]}
    m = await post(f"{MEMBER}/v1/auth/verify", "member-service", {"email": body.email, "password": body.password})
    token = issue_token(m["id"], "member", f"{m['first']} {m['last']}", memberId=m["id"])
    return {"token": token, "role": "member", "name": f"{m['first']} {m['last']}", "memberId": m["id"]}


@app.get(f"{API}/me")
async def me(request: Request):
    return read_token(request)


# --- member pages ---------------------------------------------------------------------------------


@app.get(f"{API}/member/overview")
async def member_overview(request: Request):
    t = read_token(request, "member")
    mid = t["sub"]
    m, ben, cl = await asyncio.gather(get(f"{MEMBER}/v1/members/{mid}", "member-service"),
                                      get(f"{MEMBER}/v1/members/{mid}/benefits", "member-service"),
                                      get(f"{CLAIMS}/v1/claims", "claims-service", memberId=mid, limit=5))
    center = None
    enr = (ben.get("fitness") or {}).get("enrollment")
    if enr:
        cs = await get(f"{PROVIDER}/v1/fitness-centers", "provider-service")
        center = next((c for c in cs["centers"] if c["id"] == enr["center_id"]), None)
    return {"member": {k: m[k] for k in ("id", "subscriber_id", "first", "last", "dob", "zip", "email", "status", "health_plan", "plan_name", "lob", "effective", "term_date")},
            "benefits": ben, "recentClaims": cl["claims"], "fitnessCenter": center}


@app.get(f"{API}/member/claims")
async def member_claims(request: Request):
    t = read_token(request, "member")
    return await get(f"{CLAIMS}/v1/claims", "claims-service", memberId=t["sub"], limit=100)


@app.get(f"{API}/member/claims/{{cid}}")
async def member_eob(cid: str, request: Request):
    t = read_token(request, "member")
    c = await get(f"{CLAIMS}/v1/claims/{cid}", "claims-service")
    if c["member_id"] != t["sub"]:
        raise Problem(404, "CLAIM_NOT_FOUND", "No claim with this ID")
    return await get(f"{CLAIMS}/v1/claims/{cid}/eob", "claims-service")


@app.get(f"{API}/providers")
async def providers(request: Request, specialty: str = "", zip: str = "", q: str = ""):
    read_token(request)
    return await get(f"{PROVIDER}/v1/providers", "provider-service", specialty=specialty, zip=zip, q=q, limit=12)


@app.get(f"{API}/fitness/centers")
async def centers(request: Request, zip: str = ""):
    read_token(request)
    return await get(f"{PROVIDER}/v1/fitness-centers", "provider-service", zip=zip)


class Enroll(BaseModel):
    centerId: str


@app.post(f"{API}/fitness/enrollment")
async def enroll(body: Enroll, request: Request):
    t = read_token(request, "member")
    return await post(f"{MEMBER}/v1/members/{t['sub']}/fitness", "member-service", {"centerId": body.centerId})


@app.post(f"{API}/fitness/checkins")
async def checkin(request: Request):
    t = read_token(request, "member")
    return await post(f"{MEMBER}/v1/members/{t['sub']}/fitness/checkins", "member-service", {})


# --- provider pages -------------------------------------------------------------------------------


@app.get(f"{API}/provider/overview")
async def provider_overview(request: Request):
    t = read_token(request, "provider")
    npi = t["sub"]
    p, cl, rem = await asyncio.gather(get(f"{PROVIDER}/v1/providers/{npi}", "provider-service"),
                                      get(f"{CLAIMS}/v1/claims", "claims-service", npi=npi, limit=200),
                                      get(f"{PAYMENTS}/v1/remittances", "payments-service", npi=npi, limit=5))
    by: dict[str, int] = {}
    for c in cl["claims"]:
        by[c["status"]] = by.get(c["status"], 0) + 1
    return {"provider": p, "claimsByStatus": by, "recentClaims": cl["claims"][:8], "remittances": rem["remittances"]}


class EligQ(BaseModel):
    memberId: str = Field(..., min_length=3, max_length=20)
    lastName: str = ""
    dateOfBirth: str = ""
    serviceType: str = ""
    serviceDate: str = ""


@app.post(f"{API}/provider/eligibility")
async def provider_eligibility(body: EligQ, request: Request):
    t = read_token(request, "provider")
    p = await get(f"{PROVIDER}/v1/providers/{t['sub']}", "provider-service")
    return await post(f"{MEMBER}/v1/eligibility", "member-service",
                      {"memberId": body.memberId, "lastName": body.lastName, "dateOfBirth": body.dateOfBirth,
                       "serviceType": body.serviceType or p["specialty"], "serviceDate": body.serviceDate, "npi": t["sub"], "realtime": True})


class LineIn(BaseModel):
    cpt: str
    charge: float = Field(..., gt=0, le=5000)
    units: int = Field(1, ge=1, le=8)


class ClaimForm(BaseModel):
    memberId: str
    serviceDate: str
    diagnoses: list[str] = Field(..., min_length=1, max_length=4)
    lines: list[LineIn] = Field(..., min_length=1, max_length=6)
    pcn: str = ""


@app.post(f"{API}/provider/claims", status_code=201)
async def provider_submit(body: ClaimForm, request: Request):
    t = read_token(request, "provider")
    return await post(f"{CLAIMS}/v1/claims", "claims-service",
                      {"pcn": body.pcn, "memberId": body.memberId.strip().upper(), "npi": t["sub"], "serviceDate": body.serviceDate,
                       "diagnoses": body.diagnoses, "source": "portal",
                       "lines": [{"cpt": l.cpt, "charge": round(l.charge * 100), "units": l.units} for l in body.lines]})


@app.get(f"{API}/provider/claims")
async def provider_claims(request: Request, status: str = ""):
    t = read_token(request, "provider")
    return await get(f"{CLAIMS}/v1/claims", "claims-service", npi=t["sub"], status=status, limit=100)


@app.get(f"{API}/provider/claims/{{cid}}")
async def provider_claim(cid: str, request: Request):
    t = read_token(request, "provider")
    c = await get(f"{CLAIMS}/v1/claims/{cid}", "claims-service")
    if c["npi"] != t["sub"]:
        raise Problem(404, "CLAIM_NOT_FOUND", "No claim with this ID")
    return c


@app.get(f"{API}/provider/remittances")
async def provider_remits(request: Request):
    t = read_token(request, "provider")
    return await get(f"{PAYMENTS}/v1/remittances", "payments-service", npi=t["sub"], limit=50)


@app.get(f"{API}/provider/remittances/{{pid}}")
async def provider_remit(pid: str, request: Request):
    t = read_token(request, "provider")
    r = await get(f"{PAYMENTS}/v1/remittances/{pid}", "payments-service")
    if r["npi"] != t["sub"]:
        raise Problem(404, "PAYMENT_NOT_FOUND", "No payment with this ID")
    return r


@app.get(f"{API}/reference")
async def reference():
    return {"procedures": [{"cpt": k, "description": v[0], "fee": v[1], "serviceTypes": list(v[2])} for k, v in synth.FEE_SCHEDULE.items()],
            "diagnoses": [{"code": k, "description": v} for k, v in synth.DIAGNOSES.items()],
            "serviceTypes": [{"key": k, "label": v[1]} for k, v in synth.SERVICE_TYPES.items()]}


@app.get(f"{API}/health")
async def api_health():
    return {"status": "ok", "backend": "services"}


# --- the web app ----------------------------------------------------------------------------------


@app.get("/arcwell")
async def root():
    return RedirectResponse("/arcwell/", status_code=308)


@app.get("/arcwell/{path:path}")
async def files(path: str):
    if path.startswith("api/"):
        raise Problem(404, "NOT_FOUND", "Not found")
    f = (STATIC / path).resolve()
    if path and f.is_file() and STATIC in f.parents:
        return FileResponse(f, headers={"Cache-Control": "no-cache"})
    index = STATIC / "index.html"
    if not index.is_file():
        return Response("The portal files are missing.", status_code=500)
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
