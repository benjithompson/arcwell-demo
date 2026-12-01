"""arcwell-partner-sim: the local stand-in for the systems that Arcwell does not control.

  /payer/v1/eligibility            health plan eligibility systems (one per client health plan)
  /npi/api/                        the CMS NPI registry (NPPES), same query and answer shape (version 2.1)
  /clearinghouse/v1/...            the EDI clearinghouse: 277CA and 835 delivery to the providers
  /bank/ach/v1/credits             the bank that originates the ACH (EFT) payments
  /clinical-review/v1/reviews      clinical-review-service: AI-assisted medical necessity review. Another Arcwell
                                   team builds it; it is not in any environment yet.

Owner: Arcwell Quality Engineering. State is in memory. The answers follow rules, not stored records, so any
synthetic member or provider works without a data load (see the rules in each function).
Scenarios (header X-Scenario): payer-slow, payer-down, clearinghouse-down, bank-reject, review-pend, review-deny,
review-down, npi-not-found.

The BlazeMeter virtual services (contracts in demos/arcwell/contracts) follow the same rules.
"""

from __future__ import annotations

import asyncio
import hashlib
import random
import uuid
from collections import defaultdict, deque
from datetime import date, timedelta

from fastapi import Request
from pydantic import BaseModel

from . import synth
from .common import SCENARIO, Problem, env_int, make_app, now_iso

app = make_app("arcwell partner-sim")
LATENCY_MS = env_int("SIM_LATENCY_MS", 25)
MAILBOX: dict[str, deque] = defaultdict(lambda: deque(maxlen=200))
COUNTS: dict[str, int] = defaultdict(int)
BASELINE_BY_SUB = {m[1]: m for m in synth.BASELINE_MEMBERS}
TAXONOMY = {"chiropractic": ("111N00000X", "Chiropractor"), "physical_therapy": ("225100000X", "Physical Therapist"),
            "acupuncture": ("171100000X", "Acupuncturist"), "massage_therapy": ("225700000X", "Massage Therapist")}


async def wait(kind: str):
    COUNTS[kind] += 1
    ms = LATENCY_MS
    if SCENARIO.get() == "payer-slow" and kind == "payer":
        ms += random.randint(3000, 5000)
    await asyncio.sleep(ms / 1000)
    down = {"payer": "payer-down", "clearinghouse": "clearinghouse-down", "review": "review-down"}.get(kind)
    if down and SCENARIO.get() == down:
        raise Problem(503, "UNAVAILABLE", f"{kind} is unavailable", f"Scenario {down}")


def stable(seed: str) -> random.Random:
    return random.Random(int(hashlib.sha256(seed.encode()).hexdigest()[:12], 16))


class EligIn(BaseModel):
    payerId: str = ""
    subscriberId: str
    lastName: str = ""
    dateOfBirth: str = ""


@app.post("/payer/v1/eligibility")
async def payer_eligibility(q: EligIn):
    """Rules: the prefix selects the health plan. Last digit 9: unknown subscriber (404). Last digit 8: coverage
    ended last month. Any other digit: active since January 1. Name and date of birth are taken from the request."""
    await wait("payer")
    sub = q.subscriberId.strip().upper()
    plan = synth.PLAN_BY_PREFIX.get(sub[:3])
    if not plan or sub.endswith("9"):
        raise Problem(404, "SUBSCRIBER_NOT_FOUND", "No subscriber with this ID")
    year = date.today().year
    if sub in BASELINE_BY_SUB:
        b = BASELINE_BY_SUB[sub]
        return {"payerId": plan[3], "healthPlan": plan[1], "subscriberId": sub, "firstName": b[3], "lastName": b[4], "gender": b[5],
                "dateOfBirth": b[6], "zip": b[7], "status": "active" if b[9] == "active" else "terminated",
                "effectiveDate": f"{year}-01-01", "termDate": b[10]}
    rng = stable(sub)
    p = synth.person(rng, plan[2])
    ended = sub.endswith("8")
    return {"payerId": plan[3], "healthPlan": plan[1], "subscriberId": sub, "firstName": p["first"], "lastName": q.lastName or p["last"],
            "gender": p["gender"], "dateOfBirth": q.dateOfBirth or p["dob"], "zip": p["zip"], "status": "terminated" if ended else "active",
            "effectiveDate": f"{year}-01-01", "termDate": (date.today().replace(day=1) - timedelta(days=1)).isoformat() if ended else None}


@app.get("/npi/api/")
async def npi_registry(number: str = "", version: str = "2.1"):
    """Rules: a 10-digit number with a valid check digit is a registered practitioner; any other number is not."""
    await wait("npi")
    if SCENARIO.get() == "npi-not-found" or not synth.npi_valid(number):
        return {"result_count": 0, "results": []}
    base = next((b for b in synth.BASELINE_PROVIDERS if b[0] == number), None)
    rng = stable(number)
    spec = base[3] if base else rng.choice(list(TAXONOMY))
    first, last = (base[2].split(",")[0].split(" ", 1) if base else (rng.choice(synth.FIRST_F + synth.FIRST_M), rng.choice(synth.LAST)))
    code, desc = TAXONOMY[spec]
    a = synth.address(rng)
    return {"result_count": 1, "results": [{
        "number": number, "enumeration_type": "NPI-1", "created_epoch": "1420070400000",
        "basic": {"first_name": first.upper(), "last_name": last.upper(), "status": "A", "sole_proprietor": "NO",
                  "enumeration_date": "2015-01-01"},
        "taxonomies": [{"code": code, "desc": desc, "primary": True, "state": a["state"], "license": f"{a['state']}{rng.randint(10000, 99999)}"}],
        "addresses": [{"address_purpose": "LOCATION", "address_1": a["line1"].upper(), "city": a["city"].upper(), "state": a["state"],
                       "postal_code": a["zip"], "telephone_number": synth.phone(rng)}]}]}


async def text_body(request: Request) -> str:
    return (await request.body()).decode("utf-8", "replace")


@app.post("/clearinghouse/v1/acknowledgments", status_code=202)
async def ack_277(request: Request):
    await wait("clearinghouse")
    partner = request.headers.get("x-trading-partner", "UNKNOWN")
    mid = f"MBX-{uuid.uuid4().hex[:10].upper()}"
    MAILBOX[partner].appendleft({"id": mid, "kind": "277CA", "at": now_iso(), "bytes": len(await text_body(request))})
    return {"mailboxId": mid, "status": "QUEUED", "partner": partner}


@app.post("/clearinghouse/v1/era", status_code=202)
async def era_835(request: Request):
    await wait("clearinghouse")
    partner = request.headers.get("x-trading-partner", "UNKNOWN")
    body = await text_body(request)
    if "ST*835" not in body:
        raise Problem(400, "X12_INVALID", "Expected an 835 transaction")
    mid = f"MBX-{uuid.uuid4().hex[:10].upper()}"
    MAILBOX[partner].appendleft({"id": mid, "kind": "835", "at": now_iso(), "bytes": len(body)})
    return {"mailboxId": mid, "status": "QUEUED", "partner": partner}


@app.get("/clearinghouse/v1/mailbox/{partner}")
async def mailbox(partner: str):
    return {"partner": partner, "items": list(MAILBOX[partner])}


class Credit(BaseModel):
    originator: str
    receiverName: str
    receiverNpi: str = ""
    account: str
    routing: str
    amountCents: int
    effectiveDate: str
    secCode: str = "CCD"
    addenda: str = ""


@app.post("/bank/ach/v1/credits", status_code=201)
async def ach_credit(c: Credit):
    """Rules: a positive amount is accepted and settles on the next business day. Scenario bank-reject returns R03."""
    await wait("bank")
    if SCENARIO.get() == "bank-reject":
        raise Problem(422, "ACH_RETURN_R03", "No account / unable to locate account", "Return code R03")
    if c.amountCents <= 0:
        raise Problem(422, "ACH_INVALID_AMOUNT", "The amount must be positive")
    eff = date.fromisoformat(c.effectiveDate)
    settle = eff + timedelta(days=3 if eff.weekday() == 4 else (2 if eff.weekday() == 5 else 1))
    return {"achId": f"ACH{uuid.uuid4().hex[:12].upper()}", "traceNumber": f"0110000{random.randint(10**7, 10**8 - 1)}",
            "status": "ACCEPTED", "settlementDate": settle.isoformat(), "amountCents": c.amountCents}


class ReviewIn(BaseModel):
    memberId: str
    npi: str
    serviceType: str
    visitNumber: int
    diagnoses: list[str] = []
    procedures: list[str] = []
    serviceDate: str = ""


@app.post("/clinical-review/v1/reviews", status_code=201)
async def review(r: ReviewIn):
    """Rules: visit 19 or later is denied (no documented functional improvement). A tension-type headache
    (G44.209) after visit 10 needs a clinician (pended). Other requests are approved for the next 6 visits."""
    await wait("review")
    rid = f"MNR-{uuid.uuid4().hex[:8].upper()}"
    scn = SCENARIO.get()
    if scn == "review-deny" or r.visitNumber >= 19:
        return {"reviewId": rid, "decision": "denied", "rationale": "No measurable functional improvement in the last 6 visits",
                "model": "msk-review-0.3", "confidence": 0.91}
    if scn == "review-pend" or ("G44.209" in r.diagnoses and r.visitNumber > 10):
        return {"reviewId": rid, "decision": "pended", "rationale": "Outcome scores are missing. A licensed clinician must review the notes.",
                "model": "msk-review-0.3", "confidence": 0.58}
    return {"reviewId": rid, "decision": "approved",
            "rationale": f"Functional improvement documented. Visits {r.visitNumber}–{r.visitNumber + 5} approved.",
            "approvedVisits": 6, "model": "msk-review-0.3", "confidence": 0.87}


@app.get("/sim/v1/counts")
async def counts():
    return dict(COUNTS)
