"""payments-service: provider payment cycles, ACH (EFT) credits and 835 remittance advice (ERA).

Owner: Arcwell Payments team. Database: arcwell_payments (Postgres, shared with the DriveLink platform).
Event bus: reads arcwell.claims.adjudicated (Kafka). A reconciliation step in each cycle also asks claims-service
for payable claims, so a lost event delays a payment but never loses it.
Depends on: claims-service, the bank (ACH origination, partner) and the clearinghouse (835 delivery, partner).
"""

from __future__ import annotations

import asyncio
import json
import random
from contextlib import asynccontextmanager
from datetime import date

from .common import Http, Problem, env, env_int, log, make_app, pg_pool, row, rows
from . import x12

DB_URL = env("DATABASE_URL", "postgres://arcwell_payments:arcwell_payments@postgres:5432/arcwell_payments")
CLAIMS_URL = env("CLAIMS_URL", "http://arcwell-claims:8080")
BANK = env("BANK_BASE_URL", "http://arcwell-partner-sim:8080")
CLEARINGHOUSE = env("CLEARINGHOUSE_BASE_URL", "http://arcwell-partner-sim:8080")
INTERVAL = env_int("PAYMENT_RUN_INTERVAL_S", 90)
TOPIC = "arcwell.claims.adjudicated"

SCHEMA = """
CREATE TABLE IF NOT EXISTS payables (claim_id text PRIMARY KEY, npi text NOT NULL, practice text, amount int NOT NULL, event jsonb NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now(), via text NOT NULL, payment_id text);
CREATE TABLE IF NOT EXISTS payment_runs (id text PRIMARY KEY, started_at timestamptz NOT NULL DEFAULT now(), status text NOT NULL,
  payments int NOT NULL DEFAULT 0, amount int NOT NULL DEFAULT 0, note text);
CREATE TABLE IF NOT EXISTS payments (id text PRIMARY KEY, run_id text NOT NULL, npi text NOT NULL, practice text, amount int NOT NULL,
  claims int NOT NULL, trace text NOT NULL, ach_id text, status text NOT NULL, era text, era_delivered boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(), error text);
"""

http = Http()
STATE: dict = {"consumer": "not started"}


def pool():
    return STATE["pool"]


async def add_payable(ev: dict, via: str) -> bool:
    if ev.get("status") != "ADJUDICATED" or not ev.get("paid"):
        return False
    r = await pool().fetchval("""INSERT INTO payables (claim_id, npi, practice, amount, event, via) VALUES ($1,$2,$3,$4,$5::jsonb,$6)
                                 ON CONFLICT (claim_id) DO NOTHING RETURNING claim_id""",
                              ev["claimId"], ev["npi"], ev.get("practice"), ev["paid"], json.dumps(ev, default=str), via)
    return bool(r)


async def consume():
    brokers = env("KAFKA_BROKERS")
    if not brokers:
        STATE["consumer"] = "off (no KAFKA_BROKERS)"
        return
    from aiokafka import AIOKafkaConsumer

    while True:
        consumer = AIOKafkaConsumer(TOPIC, bootstrap_servers=brokers, group_id="arcwell-payments", auto_offset_reset="earliest",
                                    value_deserializer=lambda b: json.loads(b.decode()))
        try:
            await consumer.start()
            STATE["consumer"] = "running"
            async for msg in consumer:
                try:
                    await add_payable(msg.value, "event")
                except Exception as e:  # noqa: BLE001
                    log("WARN", "event skipped", error=repr(e))
        except asyncio.CancelledError:
            await consumer.stop()
            raise
        except Exception as e:  # noqa: BLE001
            STATE["consumer"] = f"retrying ({type(e).__name__})"
            log("WARN", "event bus consumer failed; retry in 10 s", error=repr(e))
            try:
                await consumer.stop()
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(10)


async def reconcile() -> int:
    r = await http.call("GET", f"{CLAIMS_URL}/v1/claims", "claims-service", params={"status": "ADJUDICATED", "limit": "500"})
    found = 0
    known = {x["claim_id"] for x in await pool().fetch("SELECT claim_id FROM payables")}
    for c in r.json().get("claims", []):
        if c["id"] in known:
            continue
        d = (await http.call("GET", f"{CLAIMS_URL}/v1/claims/{c['id']}", "claims-service")).json()
        ev = {"claimId": d["id"], "pcn": d["pcn"], "status": d["status"], "npi": d["npi"], "practice": d["practice"], "memberId": d["member_id"],
              "memberFirst": d["member_first"] or "", "memberLast": d["member_last"] or "", "serviceDate": d["service_date"],
              "charge": d["charge"], "allowed": d["allowed"], "paid": d["paid"], "patientResp": d["patient_resp"], "lines": d["lines"]}
        if await add_payable(ev, "reconciliation"):
            found += 1
    return found


async def payment_run(note: str = "scheduled") -> dict:
    run_id = f"RUN{date.today():%y%m%d}{random.randint(0, 99999):05d}"
    await pool().execute("INSERT INTO payment_runs (id, status, note) VALUES ($1,'RUNNING',$2)", run_id, note)
    try:
        missed = await reconcile()
    except Problem as e:
        missed = 0
        log("WARN", "reconciliation skipped", error=e.title)
    open_rows = await pool().fetch("SELECT * FROM payables WHERE payment_id IS NULL ORDER BY npi, received_at")
    by_npi: dict[str, list] = {}
    for r in open_rows:
        by_npi.setdefault(r["npi"], []).append(r)
    made, total = [], 0
    for npi, items in by_npi.items():
        evs = [json.loads(i["event"]) if isinstance(i["event"], str) else i["event"] for i in items]
        amount = sum(e["paid"] for e in evs)
        pid = f"EFT{random.randint(10**8, 10**9 - 1)}"
        trace = f"{random.randint(10**9, 10**10 - 1)}"
        practice = items[0]["practice"] or "PROVIDER"
        status, ach_id, err = "SENT", None, None
        try:
            r = await http.call("POST", f"{BANK}/bank/ach/v1/credits", "bank ACH (partner)",
                                json_body={"originator": "ARCWELL HEALTH", "receiverName": practice, "receiverNpi": npi,
                                           "account": "000" + npi[-7:], "routing": "011000015", "amountCents": amount,
                                           "effectiveDate": date.today().isoformat(), "secCode": "CCD", "addenda": f"TRN*1*{trace}*1330000001"})
            if r.status_code >= 400:
                status, err = "RETURNED", r.json().get("detail", f"HTTP {r.status_code}")
            else:
                ach_id = r.json().get("achId")
        except Problem as e:
            status, err = "FAILED", e.title
        era = x12.build_835({"id": pid, "npi": npi, "practice": practice, "amount": amount, "trace": trace,
                             "date": date.today().isoformat(), "account": "000" + npi[-7:]}, evs, random.randint(1000, 999999))
        delivered = False
        if status == "SENT":
            try:
                r = await http.call("POST", f"{CLEARINGHOUSE}/clearinghouse/v1/era", "clearinghouse (partner)", content=era,
                                    headers={"Content-Type": "text/plain", "X-Trading-Partner": npi})
                delivered = r.status_code < 300
            except Problem as e:
                log("WARN", "ERA not delivered", paymentId=pid, error=e.title)
        await pool().execute("""INSERT INTO payments (id, run_id, npi, practice, amount, claims, trace, ach_id, status, era, era_delivered, error)
                                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)""",
                             pid, run_id, npi, practice, amount, len(evs), trace, ach_id, status, era, delivered, err)
        if status == "SENT":
            await pool().execute("UPDATE payables SET payment_id=$1 WHERE claim_id = ANY($2::text[])", pid, [e["claimId"] for e in evs])
            for e in evs:
                try:
                    await http.call("POST", f"{CLAIMS_URL}/v1/claims/{e['claimId']}/payment", "claims-service",
                                    json_body={"paymentId": pid, "paidDate": date.today().isoformat()})
                except Problem as ex:
                    log("WARN", "claim not marked paid", claimId=e["claimId"], error=ex.title)
            total += amount
        made.append({"paymentId": pid, "npi": npi, "practice": practice, "amount": amount, "claims": len(evs), "status": status, "error": err})
    await pool().execute("UPDATE payment_runs SET status='DONE', payments=$2, amount=$3 WHERE id=$1", run_id, len(made), total)
    if made:
        log("INFO", "payment run done", runId=run_id, payments=len(made), amount=total, reconciled=missed)
    return {"runId": run_id, "payments": made, "amount": total, "reconciled": missed}


async def scheduler():
    await asyncio.sleep(20)
    while True:
        try:
            await payment_run()
        except Exception as e:  # noqa: BLE001
            log("WARN", "payment run failed", error=repr(e))
        await asyncio.sleep(INTERVAL)


@asynccontextmanager
async def lifespan(app):
    STATE["pool"] = await pg_pool(DB_URL, SCHEMA)
    tasks = [asyncio.create_task(consume()), asyncio.create_task(scheduler())]
    yield
    for t in tasks:
        t.cancel()
    await http.close()
    await STATE["pool"].close()


app = make_app("arcwell payments-service", lifespan)


@app.post("/v1/payment-runs", status_code=201)
async def run_now():
    return await payment_run("on request")


@app.get("/v1/payment-runs")
async def runs(limit: int = 20):
    return {"runs": rows(await pool().fetch("SELECT * FROM payment_runs ORDER BY started_at DESC LIMIT $1", limit))}


@app.get("/v1/remittances")
async def remittances(npi: str = "", limit: int = 30):
    rs = await pool().fetch("""SELECT id, run_id, npi, practice, amount, claims, trace, status, era_delivered, created_at, error FROM payments
                               WHERE ($1='' OR npi=$1) ORDER BY created_at DESC LIMIT $2""", npi, limit)
    return {"remittances": rows(rs)}


@app.get("/v1/remittances/{pid}")
async def remittance(pid: str):
    r = row(await pool().fetchrow("SELECT * FROM payments WHERE id=$1", pid))
    if not r:
        raise Problem(404, "PAYMENT_NOT_FOUND", "No payment with this ID")
    r["eraParsed"] = x12.parse_835(r["era"]) if r.get("era") else None
    r["eraPretty"] = x12.pretty(r["era"]) if r.get("era") else ""
    return r


@app.get("/v1/stats")
async def stats():
    return {"consumer": STATE["consumer"], "openPayables": await pool().fetchval("SELECT count(*) FROM payables WHERE payment_id IS NULL"),
            "payments": await pool().fetchval("SELECT count(*) FROM payments"),
            "paidCents": await pool().fetchval("SELECT coalesce(sum(amount),0) FROM payments WHERE status='SENT'"),
            "intervalSeconds": INTERVAL}
