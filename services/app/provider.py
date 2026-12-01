"""provider-service: the Arcwell practitioner network, credentialing, fitness centers and provider portal accounts.

Owner: Arcwell Network team. Database: arcwell_network (Postgres, shared with the DriveLink platform).
Depends on: the NPI registry of CMS (NPPES, partner, NPI_BASE_URL) to verify each new practitioner.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from pydantic import BaseModel

from . import synth
from .common import Http, Problem, env, log, make_app, pg_pool, pwd_hash, pwd_ok, row, rows

DB_URL = env("DATABASE_URL", "postgres://arcwell_network:arcwell_network@postgres:5432/arcwell_network")
NPI_URL = env("NPI_BASE_URL", "http://arcwell-partner-sim:8080")

SCHEMA = """
CREATE TABLE IF NOT EXISTS providers (npi text PRIMARY KEY, practice text NOT NULL, clinician text NOT NULL, specialty text NOT NULL,
  network_status text NOT NULL, line1 text, city text, state text, zip text, phone text, accepting boolean NOT NULL DEFAULT true,
  credentialed_on date, npi_verified boolean NOT NULL DEFAULT false, source text NOT NULL DEFAULT 'baseline',
  created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS provider_users (email text PRIMARY KEY, npi text NOT NULL REFERENCES providers(npi) ON DELETE CASCADE, pwd text NOT NULL);
CREATE TABLE IF NOT EXISTS fitness_centers (id text PRIMARY KEY, name text NOT NULL, kind text NOT NULL, zip text NOT NULL, city text NOT NULL);
"""

http = Http()
STATE: dict = {}


async def seed(pool):
    async with pool.acquire() as c:
        for (npi, practice, clin, spec, status, email, zipc, acc) in synth.BASELINE_PROVIDERS:
            await c.execute("""INSERT INTO providers (npi, practice, clinician, specialty, network_status, line1, city, state, zip, phone,
                               accepting, credentialed_on, npi_verified) VALUES ($1,$2,$3,$4,$5,'1420 Harbor Dr','San Diego','CA',$6,'619-555-0110',$7,
                               current_date - 400, true) ON CONFLICT (npi) DO NOTHING""", npi, practice, clin, spec, status, zipc, acc)
            await c.execute("INSERT INTO provider_users VALUES ($1,$2,$3) ON CONFLICT DO NOTHING", email, npi, pwd_hash(synth.PASSWORD, npi))
        for p in synth.network_providers():
            await c.execute("""INSERT INTO providers (npi, practice, clinician, specialty, network_status, line1, city, state, zip, phone, accepting,
                               credentialed_on, npi_verified) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,current_date - 200, true)
                               ON CONFLICT (npi) DO NOTHING""", p["npi"], p["practice"], p["clinician"], p["specialty"], p["network_status"],
                            p["line1"], p["city"], p["state"], p["zip"], p["phone"], p["accepting"])
        for f in synth.FITNESS_CENTERS:
            await c.execute("INSERT INTO fitness_centers VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING", *f)
    log("INFO", "baseline ready")


@asynccontextmanager
async def lifespan(app):
    STATE["pool"] = await pg_pool(DB_URL, SCHEMA)
    await seed(STATE["pool"])
    yield
    await http.close()
    await STATE["pool"].close()


app = make_app("arcwell provider-service", lifespan)


def pool():
    return STATE["pool"]


class SignIn(BaseModel):
    email: str
    password: str


@app.post("/v1/auth/verify")
async def verify(body: SignIn):
    r = await pool().fetchrow("SELECT u.pwd, p.* FROM provider_users u JOIN providers p ON p.npi = u.npi WHERE lower(u.email)=lower($1)",
                              body.email.strip())
    if not r or not pwd_ok(body.password, r["pwd"]):
        raise Problem(401, "INVALID_CREDENTIALS", "The email or the password is not correct")
    out = row(r)
    out.pop("pwd", None)
    return out


@app.get("/v1/providers")
async def search(specialty: str = "", zip: str = "", q: str = "", network: str = "in_network", limit: int = 20):
    sql = "SELECT * FROM providers WHERE ($1 = '' OR specialty = $1) AND ($2 = '' OR network_status = $2) AND ($3 = '' OR practice ILIKE '%' || $3 || '%' OR clinician ILIKE '%' || $3 || '%')"
    rs = await pool().fetch(sql + " ORDER BY (zip = $4) DESC, abs(coalesce(nullif(regexp_replace(zip,'\\D','','g'),'')::int,0) - coalesce(nullif($4,'')::int,0)), practice LIMIT $5",
                            specialty, network if network != "any" else "", q, zip if zip.isdigit() else "", min(limit, 100))
    return {"providers": rows(rs)}


@app.get("/v1/providers/{npi}")
async def get_provider(npi: str):
    r = row(await pool().fetchrow("SELECT * FROM providers WHERE npi=$1", npi))
    if not r:
        raise Problem(404, "PROVIDER_NOT_FOUND", "No provider with this NPI")
    return r


async def npi_registry(npi: str) -> dict | None:
    r = await http.call("GET", f"{NPI_URL}/npi/api/", "NPI registry (partner)", params={"number": npi, "version": "2.1"}, ok404=True)
    data = r.json() if r.status_code == 200 else {}
    results = data.get("results") or []
    return results[0] if results else None


class Apply(BaseModel):
    npi: str
    practice: str
    clinician: str
    specialty: str
    zip: str = "92101"


@app.post("/v1/providers/applications", status_code=201)
async def apply(body: Apply):
    """Credentialing: a practitioner applies to join the network. The NPI must be valid and must be in the NPI registry."""
    if body.specialty not in synth.SERVICE_TYPES:
        raise Problem(400, "VALIDATION_FAILED", "Unknown specialty")
    if not synth.npi_valid(body.npi):
        raise Problem(422, "NPI_INVALID", "The NPI check digit is not valid")
    reg = await npi_registry(body.npi)
    status = "pending" if reg else "rejected"
    await pool().execute("""INSERT INTO providers (npi, practice, clinician, specialty, network_status, zip, npi_verified, source)
                            VALUES ($1,$2,$3,$4,$5,$6,$7,'application') ON CONFLICT (npi) DO UPDATE SET network_status=$5, npi_verified=$7""",
                         body.npi, body.practice, body.clinician, body.specialty, status, body.zip, bool(reg))
    return {"npi": body.npi, "status": status, "registry": reg,
            "reason": "" if reg else "The NPI registry has no practitioner with this NPI"}


@app.get("/v1/fitness-centers")
async def centers(zip: str = ""):
    rs = await pool().fetch("SELECT * FROM fitness_centers ORDER BY (zip = $1) DESC, (left(zip,3) = left($1,3)) DESC, name", zip)
    return {"centers": rows(rs)}


@app.get("/v1/stats")
async def stats():
    return {"providers": await pool().fetchval("SELECT count(*) FROM providers"),
            "inNetwork": await pool().fetchval("SELECT count(*) FROM providers WHERE network_status='in_network'")}
