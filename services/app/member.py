"""member-service: members, benefit plans, visit accumulators, eligibility (270/271) and enrollment (834).

Owner: Arcwell Eligibility team. Database: arcwell_member (Postgres, shared with the DriveLink platform).
Depends on: the health plan eligibility systems (partner, PAYER_BASE_URL), provider-service and claims-service
(test data packs only).

The health plan is the source of truth for coverage. It sends 834 enrollment files; between two files,
member-service asks the health plan in real time. A member who is in the health plan system but not yet in an
834 file is enrolled "just in time" on the first eligibility check.
"""

from __future__ import annotations

import json
import random
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta

from fastapi import Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import synth, x12
from .common import Http, Problem, env, log, make_app, pg_pool, pwd_hash, pwd_ok, row, rows

DB_URL = env("DATABASE_URL", "postgres://arcwell_member:arcwell_member@postgres:5432/arcwell_member")
PAYER = env("PAYER_BASE_URL", "http://arcwell-partner-sim:8080")
PROVIDER_URL = env("PROVIDER_URL", "http://arcwell-provider:8080")
CLAIMS_URL = env("CLAIMS_URL", "http://arcwell-claims:8080")

SCHEMA = """
CREATE TABLE IF NOT EXISTS health_plans (id text PRIMARY KEY, name text NOT NULL, lob text NOT NULL, payer_id text NOT NULL, prefix text NOT NULL);
CREATE TABLE IF NOT EXISTS benefit_plans (id text PRIMARY KEY, health_plan_id text NOT NULL REFERENCES health_plans(id), name text NOT NULL,
  chiro_visits int NOT NULL, pt_visits int NOT NULL, acu_visits int NOT NULL, massage_visits int NOT NULL, copay_cents int NOT NULL, fitness boolean NOT NULL);
CREATE SEQUENCE IF NOT EXISTS member_seq START 100001001;
CREATE TABLE IF NOT EXISTS members (id text PRIMARY KEY, subscriber_id text UNIQUE NOT NULL, benefit_plan_id text NOT NULL REFERENCES benefit_plans(id),
  first text NOT NULL, last text NOT NULL, gender text, dob date NOT NULL, line1 text, city text, state text, zip text,
  email text UNIQUE, phone text, pwd text, status text NOT NULL, effective date NOT NULL, term_date date,
  source text NOT NULL DEFAULT 'baseline', pack_id text, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS accumulators (member_id text REFERENCES members(id) ON DELETE CASCADE, plan_year int, service_type text,
  used int NOT NULL DEFAULT 0, carryover int NOT NULL DEFAULT 0, PRIMARY KEY (member_id, plan_year, service_type));
CREATE TABLE IF NOT EXISTS visit_events (claim_id text PRIMARY KEY, member_id text NOT NULL, service_type text NOT NULL, plan_year int NOT NULL,
  at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS fitness (member_id text PRIMARY KEY REFERENCES members(id) ON DELETE CASCADE, center_id text NOT NULL,
  enrolled_on date NOT NULL, checkins int NOT NULL DEFAULT 0, last_checkin timestamptz);
CREATE TABLE IF NOT EXISTS packs (id text PRIMARY KEY, template text NOT NULL, label text, created_at timestamptz NOT NULL DEFAULT now(), manifest jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS edi_files (id text PRIMARY KEY, kind text NOT NULL, sender text, received_at timestamptz NOT NULL DEFAULT now(), records int, raw text);
"""

http = Http()
STATE: dict = {}


async def seed(pool):
    async with pool.acquire() as c:
        for p in synth.HEALTH_PLANS:
            await c.execute("INSERT INTO health_plans VALUES ($1,$2,$3,$4,$5) ON CONFLICT (id) DO NOTHING", *p)
        for b in synth.BENEFIT_PLANS:
            await c.execute("INSERT INTO benefit_plans VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT (id) DO NOTHING", *b)
        year = date.today().year
        for (mid, sub, plan, first, last, g, dob, zipc, email, status, term, fit) in synth.BASELINE_MEMBERS:
            exists = await c.fetchval("SELECT 1 FROM members WHERE id=$1", mid)
            if exists:
                continue
            await c.execute(
                """INSERT INTO members (id, subscriber_id, benefit_plan_id, first, last, gender, dob, line1, city, state, zip, email, phone,
                   pwd, status, effective, term_date, source) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'San Diego','CA',$9,$10,$11,$12,$13,$14,$15,'baseline')""",
                mid, sub, plan, first, last, g, date.fromisoformat(dob), "2140 Garnet Ave", zipc, email, "619-555-0142",
                pwd_hash(synth.PASSWORD, mid), status, date(year, 1, 1), date.fromisoformat(term) if term else None)
            if fit:
                await c.execute("INSERT INTO fitness VALUES ($1,'FC-1001',$2,14,now() - interval '2 days') ON CONFLICT DO NOTHING",
                                mid, date(year, 2, 3))
    log("INFO", "baseline ready", members=len(synth.BASELINE_MEMBERS))


@asynccontextmanager
async def lifespan(app):
    STATE["pool"] = await pg_pool(DB_URL, SCHEMA)
    await seed(STATE["pool"])
    yield
    await http.close()
    await STATE["pool"].close()


app = make_app("arcwell member-service", lifespan)


def pool():
    return STATE["pool"]


async def next_member_id() -> str:
    n = await pool().fetchval("SELECT nextval('member_seq')")
    return f"AW{n}"


MEMBER_SQL = """SELECT m.*, b.name AS plan_name, b.health_plan_id, h.name AS health_plan, h.lob, h.payer_id,
  b.chiro_visits, b.pt_visits, b.acu_visits, b.massage_visits, b.copay_cents, b.fitness AS fitness_benefit
  FROM members m JOIN benefit_plans b ON b.id = m.benefit_plan_id JOIN health_plans h ON h.id = b.health_plan_id"""


def public(m: dict) -> dict:
    m = dict(m)
    m.pop("pwd", None)
    return m


async def get_member(member_id: str) -> dict:
    r = row(await pool().fetchrow(MEMBER_SQL + " WHERE m.id=$1", member_id))
    if not r:
        raise Problem(404, "MEMBER_NOT_FOUND", "No member with this ID")
    return r


async def accumulators(member_id: str, year: int) -> dict:
    out = {}
    for r in await pool().fetch("SELECT service_type, used, carryover FROM accumulators WHERE member_id=$1 AND plan_year=$2", member_id, year):
        out[r["service_type"]] = r["used"] + r["carryover"]
    return out


async def benefits_of(m: dict) -> list[dict]:
    year = date.today().year
    acc = await accumulators(m["id"], year)
    out = []
    for key, (code, label, col) in synth.SERVICE_TYPES.items():
        allowed = m[col]
        used = acc.get(key, 0)
        out.append({"serviceType": key, "code": code, "label": label, "covered": allowed > 0, "visitsAllowed": allowed,
                    "visitsUsed": used, "visitsRemaining": max(0, allowed - used), "copay": m["copay_cents"],
                    "reviewAfter": synth.REVIEW_AFTER_VISITS, "planYear": year})
    return out


def coverage_active(m: dict, on: date) -> bool:
    eff = date.fromisoformat(m["effective"])
    term = date.fromisoformat(m["term_date"]) if m.get("term_date") else None
    return m["status"] == "active" and eff <= on and (term is None or on <= term)


async def payer_lookup(subscriber_id: str, last: str, dob: str) -> dict | None:
    prefix = subscriber_id[:3]
    plan = synth.PLAN_BY_PREFIX.get(prefix)
    if not plan:
        return None
    r = await http.call("POST", f"{PAYER}/payer/v1/eligibility", f"{plan[1]} eligibility system (partner)", ok404=True,
                        json_body={"payerId": plan[3], "subscriberId": subscriber_id, "lastName": last, "dateOfBirth": dob})
    if r.status_code == 404:
        return None
    if r.status_code >= 400:
        raise Problem(502, "DEPENDENCY_ERROR", f"{plan[1]} eligibility system answered HTTP {r.status_code}")
    return r.json()


async def enroll_from_payer(p: dict, source: str) -> dict:
    plan = synth.PLAN_BY_PREFIX[p["subscriberId"][:3]]
    bplan = next(b for b in synth.BENEFIT_PLANS if b[1] == plan[0])
    mid = await next_member_id()
    await pool().execute(
        """INSERT INTO members (id, subscriber_id, benefit_plan_id, first, last, gender, dob, zip, status, effective, term_date, source)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) ON CONFLICT (subscriber_id) DO NOTHING""",
        mid, p["subscriberId"], bplan[0], p["firstName"], p["lastName"], p.get("gender", "U"), date.fromisoformat(p["dateOfBirth"]),
        p.get("zip", ""), "active" if p["status"] == "active" else "terminated", date.fromisoformat(p["effectiveDate"]),
        date.fromisoformat(p["termDate"]) if p.get("termDate") else None, source)
    log("INFO", "member enrolled from the health plan", subscriberId=p["subscriberId"], source=source)
    return await find_member(subscriber_id=p["subscriberId"])


async def find_member(member_id: str = "", subscriber_id: str = "") -> dict | None:
    if member_id:
        return row(await pool().fetchrow(MEMBER_SQL + " WHERE m.id=$1 OR m.subscriber_id=$1", member_id))
    if subscriber_id:
        return row(await pool().fetchrow(MEMBER_SQL + " WHERE m.subscriber_id=$1", subscriber_id))
    return None


class EligibilityIn(BaseModel):
    memberId: str = ""
    lastName: str = ""
    dateOfBirth: str = ""
    serviceType: str = "chiropractic"
    serviceDate: str = ""
    npi: str = ""
    realtime: bool = False


async def eligibility(q: EligibilityIn) -> dict:
    on = date.fromisoformat(q.serviceDate) if q.serviceDate else date.today()
    key = q.memberId.strip().upper()
    m = await find_member(member_id=key)
    source = "Arcwell enrollment (834)"
    if q.realtime or m is None:
        try:
            p = await payer_lookup(m["subscriber_id"] if m else key, q.lastName or (m or {}).get("last", ""),
                                   q.dateOfBirth or (m or {}).get("dob", ""))
            if p is None and m is None:
                return {"found": False, "active": False, "reason": "No member with this ID at Arcwell or at the health plan", "source": "health plan"}
            if p and m is None:
                m = await enroll_from_payer(p, "just-in-time")
                source = "health plan, real time (no 834 yet)"
            elif p and m:
                status = "active" if p["status"] == "active" else "terminated"
                if status != m["status"]:
                    await pool().execute("UPDATE members SET status=$2, term_date=$3 WHERE id=$1", m["id"], status,
                                         date.fromisoformat(p["termDate"]) if p.get("termDate") else None)
                    log("WARN", "eligibility drift corrected from the health plan", memberId=m["id"], was=m["status"], now=status)
                    m = await find_member(member_id=m["id"])
                source = "health plan, real time"
        except Problem as e:
            if m is None:
                raise
            source = f"Arcwell enrollment (health plan not reachable: {e.title})"
    if q.lastName and m["last"].lower() != q.lastName.strip().lower():
        return {"found": False, "active": False, "reason": "The last name does not match the member ID", "source": source}
    if q.dateOfBirth and m["dob"] != q.dateOfBirth:
        return {"found": False, "active": False, "reason": "The date of birth does not match the member ID", "source": source}
    st = synth.SERVICE_TYPES.get(q.serviceType)
    if not st:
        raise Problem(400, "VALIDATION_FAILED", f"Unknown service type {q.serviceType}")
    ben = next(b for b in await benefits_of(m) if b["serviceType"] == q.serviceType)
    active = coverage_active(m, on)
    return {"found": True, "active": active, "covered": ben["covered"], "memberId": m["id"], "subscriberId": m["subscriber_id"],
            "firstName": m["first"], "lastName": m["last"], "dateOfBirth": m["dob"], "healthPlan": m["health_plan"],
            "lineOfBusiness": m["lob"], "planName": m["plan_name"], "serviceType": q.serviceType, "serviceCode": st[0],
            "copay": m["copay_cents"], "visitsAllowed": ben["visitsAllowed"], "visitsUsed": ben["visitsUsed"],
            "visitsRemaining": ben["visitsRemaining"], "reviewAfter": synth.REVIEW_AFTER_VISITS,
            "effectiveDate": m["effective"], "termDate": m["term_date"], "source": source,
            "reason": "" if active and ben["covered"] else ("Coverage is not active on the date of service" if not active else "The plan does not cover this service")}


# --- routes ---------------------------------------------------------------------------------------


class SignIn(BaseModel):
    email: str
    password: str


@app.post("/v1/auth/verify")
async def verify(body: SignIn):
    r = await pool().fetchrow("SELECT id, pwd FROM members WHERE lower(email)=lower($1)", body.email.strip())
    if not r or not pwd_ok(body.password, r["pwd"]):
        raise Problem(401, "INVALID_CREDENTIALS", "The email or the password is not correct")
    return public(await get_member(r["id"]))


@app.get("/v1/members/{member_id}")
async def member(member_id: str):
    return public(await get_member(member_id))


@app.get("/v1/members")
async def search(subscriberId: str = "", last: str = "", limit: int = 50):
    if subscriberId:
        rs = await pool().fetch(MEMBER_SQL + " WHERE m.subscriber_id=$1", subscriberId)
    elif last:
        rs = await pool().fetch(MEMBER_SQL + " WHERE lower(m.last)=lower($1) ORDER BY m.id LIMIT $2", last, limit)
    else:
        rs = await pool().fetch(MEMBER_SQL + " ORDER BY m.created_at DESC LIMIT $1", min(limit, 200))
    return {"members": [public(m) for m in rows(rs)]}


@app.get("/v1/members/{member_id}/benefits")
async def benefits(member_id: str):
    m = await get_member(member_id)
    fit = row(await pool().fetchrow("SELECT * FROM fitness WHERE member_id=$1", member_id))
    return {"memberId": member_id, "healthPlan": m["health_plan"], "planName": m["plan_name"], "lineOfBusiness": m["lob"],
            "active": coverage_active(m, date.today()), "effectiveDate": m["effective"], "termDate": m["term_date"],
            "benefits": await benefits_of(m), "fitness": {"eligible": m["fitness_benefit"], "enrollment": fit}}


@app.post("/v1/eligibility")
async def eligibility_json(q: EligibilityIn):
    return await eligibility(q)


class Visit(BaseModel):
    claimId: str
    serviceType: str
    serviceDate: str


@app.post("/v1/members/{member_id}/visits")
async def add_visit(member_id: str, v: Visit):
    year = date.fromisoformat(v.serviceDate).year
    async with pool().acquire() as c, c.transaction():
        done = await c.fetchval("INSERT INTO visit_events VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING RETURNING claim_id",
                                v.claimId, member_id, v.serviceType, year)
        if done:
            await c.execute("""INSERT INTO accumulators (member_id, plan_year, service_type, used) VALUES ($1,$2,$3,1)
                               ON CONFLICT (member_id, plan_year, service_type) DO UPDATE SET used = accumulators.used + 1""",
                            member_id, year, v.serviceType)
    return {"recorded": bool(done)}


class FitnessIn(BaseModel):
    centerId: str


@app.post("/v1/members/{member_id}/fitness")
async def fitness_enroll(member_id: str, body: FitnessIn):
    m = await get_member(member_id)
    if not m["fitness_benefit"]:
        raise Problem(409, "NOT_ELIGIBLE", "The plan of this member has no fitness program")
    await pool().execute("""INSERT INTO fitness VALUES ($1,$2,current_date,0,NULL)
                            ON CONFLICT (member_id) DO UPDATE SET center_id=$2""", member_id, body.centerId)
    return row(await pool().fetchrow("SELECT * FROM fitness WHERE member_id=$1", member_id))


@app.post("/v1/members/{member_id}/fitness/checkins")
async def fitness_checkin(member_id: str):
    r = await pool().fetchrow("UPDATE fitness SET checkins=checkins+1, last_checkin=now() WHERE member_id=$1 RETURNING *", member_id)
    if not r:
        raise Problem(409, "NOT_ENROLLED", "Choose a fitness center first")
    return row(r)


# --- EDI: 270/271 and 834 -------------------------------------------------------------------------


async def body_text(request: Request) -> str:
    raw = (await request.body()).decode("utf-8", "replace")
    if not raw.strip():
        raise Problem(400, "X12_INVALID", "The body is empty. Send the X12 file as text/plain.")
    return raw


@app.post("/arcwell/edi/270", response_class=PlainTextResponse)
async def edi_270(request: Request):
    q = x12.parse_270(await body_text(request))
    code_to_type = {"33": "chiropractic", "PT": "physical_therapy"}
    res = await eligibility(EligibilityIn(memberId=q["member"].get("id", ""), lastName=q["member"].get("last", ""),
                                          dateOfBirth=q["member"].get("dob", ""), serviceType=code_to_type.get(q["serviceCode"], "chiropractic"),
                                          npi=q["npi"], realtime=True))
    return PlainTextResponse(x12.build_271(q, res, random.randint(1000, 999999)), media_type="text/plain")


@app.post("/arcwell/edi/834")
async def edi_834(request: Request):
    raw = await body_text(request)
    head, members = x12.parse_834(raw)
    added = updated = 0
    fid = f"EDI834-{uuid.uuid4().hex[:10].upper()}"
    for p in members:
        sub = p.get("subscriberId", "")
        hp = synth.PLAN_BY_PREFIX.get(sub[:3])
        if not hp:
            continue
        plan = next(b for b in synth.BENEFIT_PLANS if b[1] == hp[0])
        exists = await pool().fetchval("SELECT id FROM members WHERE subscriber_id=$1", sub)
        term = date.fromisoformat(p["term"]) if p.get("term") else None
        status = "terminated" if p.get("maintenance") == "024" or (term and term < date.today()) else "active"
        if exists:
            await pool().execute("UPDATE members SET status=$2, term_date=$3, zip=coalesce($4, zip) WHERE id=$1", exists, status, term, p.get("zip"))
            updated += 1
        else:
            mid = await next_member_id()
            await pool().execute(
                """INSERT INTO members (id, subscriber_id, benefit_plan_id, first, last, gender, dob, line1, city, state, zip, status, effective, term_date, source)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,'834')""",
                mid, sub, plan[0], p.get("first", ""), p.get("last", ""), p.get("gender", "U"), date.fromisoformat(p["dob"]),
                p.get("line1"), p.get("city"), p.get("state"), p.get("zip"), status,
                date.fromisoformat(p.get("effective") or f"{date.today().year}-01-01"), term)
            added += 1
    await pool().execute("INSERT INTO edi_files VALUES ($1,'834',$2,now(),$3,$4)", fid, head["sender"], len(members), raw[:200000])
    return {"fileId": fid, "sender": head["sender"], "records": len(members), "added": added, "updated": updated}


# --- test data packs (synthetic, linked records) --------------------------------------------------

TEMPLATES = {
    "active-member": "A commercial member with full musculoskeletal benefits and no visits used",
    "medicare-fitness": "A Medicare Advantage member, enrolled in the fitness program at a center near home",
    "near-visit-limit": "A Medicare Advantage member with 11 of 12 chiropractic visits used (the next visit needs clinical review)",
    "terminated-coverage": "A commercial member whose coverage ended last month (claims deny with CARC 27)",
    "not-yet-enrolled": "A subscriber who exists only at the health plan: no 834 yet, so eligibility asks the health plan",
    "edi-batch": "N active members and one 837P file with a claim for each of them, for load and EDI tests",
}


class PackIn(BaseModel):
    template: str = "active-member"
    count: int = Field(1, ge=1, le=500)
    label: str = ""
    seed: int | None = None


@app.get("/arcwell/qe/test-data/v1/templates")
async def templates():
    return {"templates": [{"name": k, "description": v} for k, v in TEMPLATES.items()]}


async def create_member(rng: random.Random, plan_id: str, pack_id: str, status="active", term: date | None = None,
                        carry: dict | None = None) -> dict:
    hp_id = next(b[1] for b in synth.BENEFIT_PLANS if b[0] == plan_id)
    hp = next(h for h in synth.HEALTH_PLANS if h[0] == hp_id)
    p = synth.person(rng, hp[2])
    mid = await next_member_id()
    sub = synth.subscriber_id(rng, hp[4])
    email = f"{p['first'].lower()}.{p['last'].lower()}.{mid[-5:]}@member.arcwell.test"
    year = date.today().year
    await pool().execute(
        """INSERT INTO members (id, subscriber_id, benefit_plan_id, first, last, gender, dob, line1, city, state, zip, email, phone, pwd,
           status, effective, term_date, source, pack_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,'test-data',$18)""",
        mid, sub, plan_id, p["first"], p["last"], p["gender"], date.fromisoformat(p["dob"]), p["line1"], p["city"], p["state"], p["zip"],
        email, synth.phone(rng), pwd_hash(synth.PASSWORD, mid), status, date(year, 1, 1), term, pack_id)
    for st, n in (carry or {}).items():
        await pool().execute("INSERT INTO accumulators (member_id, plan_year, service_type, carryover) VALUES ($1,$2,$3,$4)", mid, year, st, n)
    return {"memberId": mid, "subscriberId": sub, "firstName": p["first"], "lastName": p["last"], "dateOfBirth": p["dob"],
            "gender": p["gender"], "zip": p["zip"], "email": email, "password": synth.PASSWORD, "plan": plan_id, "status": status}


@app.post("/arcwell/qe/test-data/v1/packs", status_code=201)
async def make_pack(body: PackIn):
    if body.template not in TEMPLATES:
        raise Problem(400, "UNKNOWN_TEMPLATE", f"Unknown template. Templates: {', '.join(TEMPLATES)}")
    pid = f"PCK-{uuid.uuid4().hex[:8].upper()}"
    rng = random.Random(body.seed if body.seed is not None else uuid.uuid4().int)
    out: dict = {"packId": pid, "template": body.template, "label": body.label, "members": [], "notes": TEMPLATES[body.template]}
    n = body.count
    if body.template == "active-member":
        out["members"] = [await create_member(rng, "SUMMIT-PPO-MSK", pid) for _ in range(n)]
    elif body.template == "medicare-fitness":
        for _ in range(n):
            m = await create_member(rng, "BAYVIEW-MA-ACTIVE", pid)
            center = rng.choice(synth.FITNESS_CENTERS)
            await pool().execute("INSERT INTO fitness VALUES ($1,$2,current_date,0,NULL)", m["memberId"], center[0])
            m["fitnessCenter"] = center[1]
            out["members"].append(m)
    elif body.template == "near-visit-limit":
        out["members"] = [await create_member(rng, "BAYVIEW-MA-ACTIVE", pid, carry={"chiropractic": 11}) for _ in range(n)]
    elif body.template == "terminated-coverage":
        last_month = date.today().replace(day=1) - timedelta(days=1)
        out["members"] = [await create_member(rng, "SUMMIT-PPO-MSK", pid, "terminated", last_month) for _ in range(n)]
    elif body.template == "not-yet-enrolled":
        for _ in range(n):
            p = synth.person(rng, "Commercial")
            out["members"].append({"subscriberId": synth.subscriber_id(rng, "SHP"), "firstName": p["first"], "lastName": p["last"],
                                   "dateOfBirth": p["dob"], "note": "Not at Arcwell. The health plan system knows this subscriber."})
    elif body.template == "edi-batch":
        claims = []
        for i in range(n):
            m = await create_member(rng, "SUMMIT-PPO-MSK", pid)
            out["members"].append(m)
            cpts, dxs = synth.TYPICAL["chiropractic"]
            cpt = rng.choice(cpts)
            claims.append({"pcn": f"{pid[-6:]}{i + 1:04d}", "member": {"id": m["memberId"], "first": m["firstName"], "last": m["lastName"],
                           "dob": m["dateOfBirth"], "gender": m["gender"]},
                           "provider": {"npi": synth.NPI_HARBORVIEW, "practice": "Harborview Chiropractic"},
                           "serviceDate": (date.today() - timedelta(days=rng.randint(1, 20))).isoformat(),
                           "diagnoses": [dxs[0], dxs[1]], "lines": [{"cpt": cpt, "charge": synth.FEE_SCHEDULE[cpt][1] + 2500, "units": 1}]})
        out["provider"] = {"npi": synth.NPI_HARBORVIEW, "practice": "Harborview Chiropractic"}
        out["x12_837"] = x12.build_837p(claims, "CLEARHOUSE01", rng.randint(1000, 999999))
    await pool().execute("INSERT INTO packs VALUES ($1,$2,$3,now(),$4::jsonb)", pid, body.template, body.label, json.dumps(out))
    log("INFO", "test data pack ready", packId=pid, template=body.template, members=len(out["members"]))
    return out


@app.get("/arcwell/qe/test-data/v1/packs")
async def list_packs(limit: int = 20):
    rs = await pool().fetch("SELECT id, template, label, created_at, jsonb_array_length(manifest->'members') AS members FROM packs ORDER BY created_at DESC LIMIT $1", limit)
    return {"packs": rows(rs)}


@app.get("/arcwell/qe/test-data/v1/packs/{pack_id}")
async def get_pack(pack_id: str):
    r = await pool().fetchrow("SELECT manifest FROM packs WHERE id=$1", pack_id)
    if not r:
        raise Problem(404, "PACK_NOT_FOUND", "No pack with this ID")
    return json.loads(r["manifest"])


@app.delete("/arcwell/qe/test-data/v1/packs/{pack_id}", status_code=204)
async def delete_pack(pack_id: str):
    await pool().execute("DELETE FROM members WHERE pack_id=$1", pack_id)
    await pool().execute("DELETE FROM packs WHERE id=$1", pack_id)


@app.get("/v1/stats")
async def stats():
    return {"members": await pool().fetchval("SELECT count(*) FROM members"),
            "testData": await pool().fetchval("SELECT count(*) FROM members WHERE source='test-data'"),
            "packs": await pool().fetchval("SELECT count(*) FROM packs")}
