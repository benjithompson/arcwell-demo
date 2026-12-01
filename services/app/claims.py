"""claims-service: claim intake (837P and the provider portal), adjudication, acknowledgments (999, 277CA).

Owner: Arcwell Claims team. Database: arcwell_claims (Postgres, shared with the DriveLink platform).
Event bus: publishes arcwell.claims.adjudicated (Kafka, shared with the DriveLink platform).
Depends on: member-service (eligibility, visits), provider-service (network status),
clinical-review-service (medical necessity review: in development by another team, so a stand-in answers),
and the clearinghouse (partner) for the 277CA claim acknowledgments.

Adjudication, in order: provider in network -> member eligible on the date of service -> service covered ->
visits left -> medical necessity review after visit 6 -> price with the fee schedule -> copay -> payable.
"""

from __future__ import annotations

import json
import random
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

from fastapi import Request
from pydantic import BaseModel, Field

from . import synth, x12
from .common import Bus, Http, Problem, env, log, make_app, pg_pool, row, rows

DB_URL = env("DATABASE_URL", "postgres://arcwell_claims:arcwell_claims@postgres:5432/arcwell_claims")
MEMBER_URL = env("MEMBER_URL", "http://arcwell-member:8080")
PROVIDER_URL = env("PROVIDER_URL", "http://arcwell-provider:8080")
REVIEW_URL = env("CLINICAL_REVIEW_URL", "http://arcwell-partner-sim:8080")
CLEARINGHOUSE = env("CLEARINGHOUSE_BASE_URL", "http://arcwell-partner-sim:8080")
TOPIC = "arcwell.claims.adjudicated"

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (id text PRIMARY KEY, pcn text NOT NULL, source text NOT NULL, file_id text,
  member_id text NOT NULL, member_first text, member_last text, member_dob text, npi text NOT NULL, practice text,
  service_type text, service_date date NOT NULL, diagnoses text[] NOT NULL, lines jsonb NOT NULL,
  charge int NOT NULL, allowed int NOT NULL DEFAULT 0, paid int NOT NULL DEFAULT 0, patient_resp int NOT NULL DEFAULT 0,
  status text NOT NULL, carc text, reason text, review_id text, payment_id text, paid_date date, steps jsonb NOT NULL DEFAULT '[]',
  created_at timestamptz NOT NULL DEFAULT now(), adjudicated_at timestamptz, UNIQUE (npi, pcn));
CREATE INDEX IF NOT EXISTS claims_member ON claims (member_id, service_date DESC);
CREATE TABLE IF NOT EXISTS edi_files (id text PRIMARY KEY, kind text NOT NULL, sender text, received_at timestamptz NOT NULL DEFAULT now(),
  claims int NOT NULL, accepted int NOT NULL, rejected int NOT NULL, ack text, raw text);
"""

http = Http()
bus = Bus()
STATE: dict = {}


def pool():
    return STATE["pool"]


class Line(BaseModel):
    cpt: str
    charge: int = Field(..., ge=0, description="cents")
    units: int = Field(1, ge=1, le=8)


class ClaimIn(BaseModel):
    pcn: str = ""
    memberId: str
    npi: str
    serviceDate: str
    diagnoses: list[str] = Field(..., min_length=1, max_length=12)
    lines: list[Line] = Field(..., min_length=1, max_length=12)
    source: str = "portal"


def new_id() -> str:
    return f"CLM{datetime.now():%y%m%d}{random.randint(0, 999999):06d}"


class Trail:
    def __init__(self):
        self.steps: list[dict] = []

    def add(self, check: str, result: str, detail: str, dependency: str = ""):
        self.steps.append({"check": check, "result": result, "detail": detail, "dependency": dependency})


async def adjudicate(c: ClaimIn, file_id: str | None = None, member_hint: dict | None = None) -> dict:
    cid = new_id()
    pcn = c.pcn or f"P{random.randint(10**7, 10**8 - 1)}"
    if await pool().fetchval("SELECT 1 FROM claims WHERE npi=$1 AND pcn=$2", c.npi, pcn):
        raise Problem(409, "DUPLICATE_CLAIM", "This provider already sent a claim with this patient control number", extra={"pcn": pcn})
    t = Trail()
    status, carc, reason, review_id = "ADJUDICATED", None, "", None
    svc_date = date.fromisoformat(c.serviceDate)
    charge = sum(l.charge for l in c.lines)
    member = dict(member_hint or {})
    provider: dict = {}
    service_type = "chiropractic"
    eligibility: dict = {}

    def deny(code: str, why: str):
        nonlocal status, carc, reason
        status, carc, reason = "DENIED", code, why

    # 1. provider
    r = await http.call("GET", f"{PROVIDER_URL}/v1/providers/{c.npi}", "provider-service", ok404=True)
    if r.status_code == 404:
        t.add("Provider", "fail", f"NPI {c.npi} is not in the Arcwell network", "provider-service")
        deny("242", synth.CARC["242"])
    else:
        provider = r.json()
        service_type = provider["specialty"]
        if provider["network_status"] != "in_network":
            t.add("Provider", "fail", f"{provider['practice']} is {provider['network_status'].replace('_', ' ')}", "provider-service")
            deny("242", synth.CARC["242"])
        else:
            t.add("Provider", "pass", f"{provider['practice']} is in network ({synth.SERVICE_TYPES[service_type][1]})", "provider-service")
    # 2. coding
    bad = [l.cpt for l in c.lines if l.cpt not in synth.FEE_SCHEDULE or service_type not in synth.FEE_SCHEDULE[l.cpt][2]]
    if status != "DENIED":
        if bad:
            t.add("Coding", "fail", f"CPT {', '.join(bad)} is not valid for {synth.SERVICE_TYPES[service_type][1].lower()}")
            deny("16", synth.CARC["16"])
        else:
            t.add("Coding", "pass", f"{len(c.lines)} line(s), ICD-10 {', '.join(c.diagnoses)}")
    # 3. eligibility
    if status != "DENIED":
        r = await http.call("POST", f"{MEMBER_URL}/v1/eligibility", "member-service",
                            json_body={"memberId": c.memberId, "serviceType": service_type, "serviceDate": c.serviceDate, "npi": c.npi})
        if r.status_code >= 400:
            raise Problem(502, "DEPENDENCY_ERROR", f"member-service answered HTTP {r.status_code}")
        eligibility = r.json()
        if not eligibility.get("found"):
            t.add("Eligibility", "fail", eligibility.get("reason", "Member not found"), "member-service")
            deny("31", synth.CARC["31"])
        else:
            member = {"id": eligibility["memberId"], "first": eligibility["firstName"], "last": eligibility["lastName"], "dob": eligibility["dateOfBirth"]}
            if not eligibility["active"]:
                t.add("Eligibility", "fail", f"Coverage not active on {c.serviceDate} (ended {eligibility.get('termDate') or '—'})", "member-service")
                deny("27", synth.CARC["27"])
            elif not eligibility["covered"]:
                t.add("Eligibility", "fail", f"{eligibility['planName']} does not cover {service_type.replace('_', ' ')}", "member-service")
                deny("96", "Non-covered charge")
            else:
                t.add("Eligibility", "pass", f"{eligibility['planName']} · {eligibility['healthPlan']} · source: {eligibility['source']}", "member-service")
    # 4. visit limit and medical necessity
    visit_no = 0
    if status != "DENIED":
        visit_no = eligibility["visitsUsed"] + 1
        if eligibility["visitsRemaining"] <= 0:
            t.add("Visit limit", "fail", f"All {eligibility['visitsAllowed']} visits of {svc_date.year} are used", "member-service")
            deny("119", synth.CARC["119"])
        else:
            t.add("Visit limit", "pass", f"Visit {visit_no} of {eligibility['visitsAllowed']}")
    if status != "DENIED" and visit_no > synth.REVIEW_AFTER_VISITS:
        try:
            r = await http.call("POST", f"{REVIEW_URL}/clinical-review/v1/reviews", "clinical-review-service",
                                json_body={"memberId": member["id"], "npi": c.npi, "serviceType": service_type, "visitNumber": visit_no,
                                           "diagnoses": c.diagnoses, "procedures": [l.cpt for l in c.lines], "serviceDate": c.serviceDate})
            if r.status_code >= 400:
                raise Problem(502, "DEPENDENCY_ERROR", f"clinical-review-service answered HTTP {r.status_code}")
            rv = r.json()
            review_id = rv.get("reviewId")
            if rv.get("decision") == "approved":
                t.add("Medical necessity", "pass", f"Review {review_id}: {rv.get('rationale', 'approved')}", "clinical-review-service")
            elif rv.get("decision") == "denied":
                t.add("Medical necessity", "fail", f"Review {review_id}: {rv.get('rationale', 'denied')}", "clinical-review-service")
                deny("50", synth.CARC["50"])
            else:
                t.add("Medical necessity", "wait", f"Review {review_id} needs a clinician: {rv.get('rationale', '')}", "clinical-review-service")
                status, reason = "PENDED_REVIEW", "Waiting for clinical review"
        except Problem as e:
            t.add("Medical necessity", "wait", f"Not reachable ({e.title}). The claim waits for review.", "clinical-review-service")
            status, reason = "PENDED_REVIEW", "Clinical review is not reachable"
    # 5. pricing
    priced = []
    allowed_total = paid_total = resp_total = 0
    copay_left = eligibility.get("copay", 0) if status == "ADJUDICATED" else 0
    for l in c.lines:
        fee = synth.FEE_SCHEDULE.get(l.cpt, ("", 0, ()))[1] * l.units
        allowed = min(l.charge, fee) if status == "ADJUDICATED" else 0
        adj = []
        if status == "DENIED":
            adj.append({"group": "CO" if carc != "27" else "PR", "carc": carc, "amount": l.charge})
        elif status == "ADJUDICATED":
            if l.charge > allowed:
                adj.append({"group": "CO", "carc": "45", "amount": l.charge - allowed})
            cp = min(copay_left, allowed)
            if cp:
                adj.append({"group": "PR", "carc": "3", "amount": cp})
                copay_left -= cp
            resp_total += cp
            paid_total += allowed - cp
        allowed_total += allowed
        priced.append({"cpt": l.cpt, "description": synth.FEE_SCHEDULE.get(l.cpt, ("Unknown",))[0], "units": l.units, "charge": l.charge,
                       "allowed": allowed, "paid": (allowed - sum(a["amount"] for a in adj if a["carc"] == "3")) if status == "ADJUDICATED" else 0,
                       "adjustments": adj})
    if status == "ADJUDICATED":
        t.add("Pricing", "pass", f"Allowed ${allowed_total / 100:.2f} (fee schedule), copay ${resp_total / 100:.2f}, plan pays ${paid_total / 100:.2f}")
    if status == "DENIED" and carc == "27":
        resp_total = charge
    await pool().execute(
        """INSERT INTO claims (id, pcn, source, file_id, member_id, member_first, member_last, member_dob, npi, practice, service_type,
           service_date, diagnoses, lines, charge, allowed, paid, patient_resp, status, carc, reason, review_id, steps, adjudicated_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14::jsonb,$15,$16,$17,$18,$19,$20,$21,$22,$23::jsonb,now())""",
        cid, pcn, c.source, file_id, member.get("id") or c.memberId, member.get("first"), member.get("last"), member.get("dob"), c.npi,
        provider.get("practice"), service_type, svc_date, c.diagnoses, json.dumps(priced), charge, allowed_total, paid_total, resp_total,
        status, carc, reason, review_id, json.dumps(t.steps))
    if status == "ADJUDICATED":
        await http.call("POST", f"{MEMBER_URL}/v1/members/{member['id']}/visits", "member-service",
                        json_body={"claimId": cid, "serviceType": service_type, "serviceDate": c.serviceDate})
    claim = await get_claim(cid)
    await bus.publish(TOPIC, c.npi, event(claim))
    log("INFO", "claim adjudicated", claimId=cid, status=status, carc=carc, paid=paid_total, source=c.source)
    return claim


def event(c: dict) -> dict:
    return {"claimId": c["id"], "pcn": c["pcn"], "status": c["status"], "npi": c["npi"], "practice": c["practice"],
            "memberId": c["member_id"], "memberFirst": c["member_first"] or "", "memberLast": c["member_last"] or "",
            "serviceDate": c["service_date"], "charge": c["charge"], "allowed": c["allowed"], "paid": c["paid"],
            "patientResp": c["patient_resp"], "carc": c["carc"], "lines": c["lines"], "at": c["adjudicated_at"]}


async def get_claim(cid: str) -> dict:
    r = row(await pool().fetchrow("SELECT * FROM claims WHERE id=$1", cid))
    if not r:
        raise Problem(404, "CLAIM_NOT_FOUND", "No claim with this ID")
    for k in ("lines", "steps"):
        if isinstance(r[k], str):
            r[k] = json.loads(r[k])
    return r


async def seed():
    if await pool().fetchval("SELECT count(*) FROM claims WHERE source='baseline'"):
        return
    for i, (mid, npi, days, cpts, dxs) in enumerate(synth.BASELINE_CLAIMS):
        lines = [Line(cpt=cpt, charge=synth.FEE_SCHEDULE[cpt][1] + 1500) for cpt in cpts]
        try:
            await adjudicate(ClaimIn(pcn=f"BL{i + 1:05d}", memberId=mid, npi=npi, diagnoses=dxs, lines=lines, source="baseline",
                                     serviceDate=(date.today() - timedelta(days=days)).isoformat()))
        except Problem as e:
            log("WARN", "baseline claim failed", error=e.title)
    log("INFO", "baseline claims ready", claims=len(synth.BASELINE_CLAIMS))


@asynccontextmanager
async def lifespan(app):
    STATE["pool"] = await pg_pool(DB_URL, SCHEMA)
    await bus.start()
    await seed()
    yield
    await bus.stop()
    await http.close()
    await STATE["pool"].close()


app = make_app("arcwell claims-service", lifespan)


@app.post("/v1/claims", status_code=201)
async def submit(c: ClaimIn):
    return await adjudicate(c)


@app.get("/v1/claims")
async def list_claims(memberId: str = "", npi: str = "", status: str = "", limit: int = 50):
    rs = await pool().fetch("""SELECT id, pcn, source, member_id, member_first, member_last, npi, practice, service_type, service_date, charge,
                               allowed, paid, patient_resp, status, carc, reason, payment_id, paid_date, created_at FROM claims
                               WHERE ($1='' OR member_id=$1) AND ($2='' OR npi=$2) AND ($3='' OR status=$3)
                               ORDER BY service_date DESC, created_at DESC LIMIT $4""", memberId, npi, status, min(limit, 500))
    return {"claims": rows(rs)}


@app.get("/v1/claims/{cid}")
async def claim(cid: str):
    return await get_claim(cid)


@app.get("/v1/claims/{cid}/eob")
async def eob(cid: str):
    c = await get_claim(cid)
    notes = []
    for ln in c["lines"]:
        for a in ln["adjustments"]:
            text = synth.CARC.get(a["carc"], "Adjustment")
            who = "You may owe this amount" if a["group"] == "PR" else "The provider cannot bill you for this amount"
            notes.append({"code": f"{a['group']}-{a['carc']}", "text": text, "who": who, "amount": a["amount"]})
    return {"claimId": c["id"], "status": c["status"], "provider": c["practice"], "serviceDate": c["service_date"],
            "billed": c["charge"], "allowed": c["allowed"], "planPaid": c["paid"], "youOwe": c["patient_resp"],
            "lines": c["lines"], "notes": notes, "reason": c["reason"], "paymentId": c["payment_id"], "paidDate": c["paid_date"],
            "disclaimer": "This is not a bill."}


class Paid(BaseModel):
    paymentId: str
    paidDate: str


@app.post("/v1/claims/{cid}/payment")
async def mark_paid(cid: str, p: Paid):
    await pool().execute("UPDATE claims SET status='PAID', payment_id=$2, paid_date=$3 WHERE id=$1 AND status='ADJUDICATED'",
                         cid, p.paymentId, date.fromisoformat(p.paidDate))
    return {"claimId": cid, "status": "PAID"}


@app.post("/arcwell/edi/837")
async def edi_837(request: Request):
    raw = (await request.body()).decode("utf-8", "replace")
    if not raw.strip():
        raise Problem(400, "X12_INVALID", "The body is empty. Send the 837P file as text/plain.")
    head, parsed = x12.parse_837p(raw)
    fid = f"EDI837-{uuid.uuid4().hex[:10].upper()}"
    results, acks = [], []
    for p in parsed:
        m = p["member"]
        try:
            c = await adjudicate(ClaimIn(pcn=p["pcn"], memberId=m.get("id", ""), npi=p["provider"]["npi"], serviceDate=p["serviceDate"],
                                         diagnoses=p["diagnoses"] or ["M54.50"], source="edi",
                                         lines=[Line(cpt=l["cpt"], charge=l["charge"], units=l["units"]) for l in p["lines"]]),
                                 file_id=fid, member_hint=m)
            results.append({"pcn": p["pcn"], "claimId": c["id"], "status": c["status"], "carc": c["carc"], "paid": c["paid"]})
            acks.append({"pcn": p["pcn"], "claimId": c["id"], "status": "ACCEPTED", "charge": c["charge"], "memberId": c["member_id"],
                         "memberFirst": c["member_first"] or m.get("first", ""), "memberLast": c["member_last"] or m.get("last", "")})
        except Problem as e:
            results.append({"pcn": p["pcn"], "claimId": None, "status": "REJECTED", "reason": e.title})
            acks.append({"pcn": p["pcn"], "claimId": "", "status": "REJECTED", "charge": p["charge"], "memberId": m.get("id", ""),
                         "memberFirst": m.get("first", ""), "memberLast": m.get("last", "")})
    accepted = sum(1 for r in results if r["status"] != "REJECTED")
    ack999 = x12.build_999(head, accepted, len(results) - accepted, random.randint(1000, 999999))
    ack277 = x12.build_277ca(acks, head["sender"] or "SUBMITTER", random.randint(1000, 999999))
    delivered = False
    try:
        r = await http.call("POST", f"{CLEARINGHOUSE}/clearinghouse/v1/acknowledgments", "clearinghouse (partner)", content=ack277,
                            headers={"Content-Type": "text/plain", "X-Trading-Partner": head["sender"] or "SUBMITTER"})
        delivered = r.status_code < 300
    except Problem as e:
        log("WARN", "277CA not delivered", error=e.title)
    await pool().execute("INSERT INTO edi_files VALUES ($1,'837P',$2,now(),$3,$4,$5,$6,$7)", fid, head["sender"], len(results), accepted,
                         len(results) - accepted, ack999, raw[:500000])
    return {"fileId": fid, "sender": head["sender"], "claims": len(results), "accepted": accepted, "rejected": len(results) - accepted,
            "results": results, "ack999": ack999, "ack277ca": ack277, "ack277caDelivered": delivered}


@app.get("/v1/files")
async def files(limit: int = 20):
    return {"files": rows(await pool().fetch("SELECT id, kind, sender, received_at, claims, accepted, rejected FROM edi_files ORDER BY received_at DESC LIMIT $1", limit))}


@app.get("/v1/stats")
async def stats():
    by = {r["status"]: r["n"] for r in await pool().fetch("SELECT status, count(*) AS n FROM claims GROUP BY status")}
    return {"byStatus": by, "total": sum(by.values()),
            "lastHour": await pool().fetchval("SELECT count(*) FROM claims WHERE created_at > now() - interval '1 hour'")}
