"""Shared code of the Arcwell services: settings, JSON logs, correlation id, problems, Postgres, HTTP, JWT, Kafka.

Each service is one FastAPI app (member, provider, claims, payments, portal, partner-sim). They share this module
so that each one logs, fails and propagates the correlation id in the same way.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone

import asyncpg
import httpx
import jwt
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

SERVICE = os.environ.get("SERVICE", "arcwell")
VERSION = "1.0.0"
CID: contextvars.ContextVar[str] = contextvars.ContextVar("cid", default="")
SCENARIO: contextvars.ContextVar[str] = contextvars.ContextVar("scenario", default="")


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or "").strip() or default


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def log(level: str, msg: str, **fields) -> None:
    entry = {"ts": now_iso(), "level": level.lower(), "service": f"arcwell-{SERVICE}",
             "correlationId": CID.get() or None, "msg": msg}
    entry.update({k: v for k, v in fields.items() if v is not None})
    print(json.dumps(entry, default=str), flush=True)


# --- problems (RFC 9457) -------------------------------------------------------------------------


class Problem(Exception):
    def __init__(self, status: int, code: str, title: str, detail: str = "", extra: dict | None = None):
        super().__init__(title)
        self.status, self.code, self.title, self.detail, self.extra = status, code, title, detail or title, extra or {}


def problem_response(status: int, code: str, title: str, detail: str = "", extra: dict | None = None) -> JSONResponse:
    body = {"type": f"https://arcwell.test/problems/{code.lower().replace('_', '-')}", "title": title,
            "status": status, "code": code, "detail": detail or title, "correlationId": CID.get(), **(extra or {})}
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


def make_app(title: str, lifespan=None) -> FastAPI:
    app = FastAPI(title=title, version=VERSION, docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def envelope(request: Request, call_next):
        started = time.perf_counter()
        cid = request.headers.get("x-correlation-id") or f"aw-{uuid.uuid4()}"
        t1, t2 = CID.set(cid), SCENARIO.set((request.headers.get("x-scenario") or "").strip().lower())
        try:
            try:
                response = await call_next(request)
            except Problem as p:
                response = problem_response(p.status, p.code, p.title, p.detail, p.extra)
            except Exception as exc:  # noqa: BLE001 - one problem body for every crash
                log("ERROR", "unhandled error", error=repr(exc), path=request.url.path)
                response = problem_response(500, "INTERNAL", "Internal error")
            response.headers["X-Correlation-Id"] = cid
            if request.url.path != "/healthz":
                log("INFO", "request", method=request.method, path=request.url.path, status=response.status_code,
                    ms=round((time.perf_counter() - started) * 1000, 1), scenario=SCENARIO.get() or None)
            return response
        finally:
            CID.reset(t1)
            SCENARIO.reset(t2)

    @app.exception_handler(Problem)
    async def on_problem(_: Request, p: Problem):
        return problem_response(p.status, p.code, p.title, p.detail, p.extra)

    @app.exception_handler(StarletteHTTPException)
    async def on_http(_: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            return problem_response(404, "NOT_FOUND", "Not found")
        if exc.status_code == 405:
            return problem_response(405, "METHOD_NOT_ALLOWED", "Method not allowed")
        return problem_response(exc.status_code, "HTTP_ERROR", str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def on_invalid(_: Request, exc: RequestValidationError):
        errors = [{"field": ".".join(str(x) for x in e.get("loc", [])[1:]), "message": e.get("msg", "")} for e in exc.errors()]
        return problem_response(400, "VALIDATION_FAILED", "The request is not valid", extra={"errors": errors})

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"status": "ok", "service": f"arcwell-{SERVICE}", "version": VERSION}

    return app


# --- Postgres -------------------------------------------------------------------------------------


async def pg_pool(url: str, schema_sql: str) -> asyncpg.Pool:
    last: Exception | None = None
    for _ in range(40):
        try:
            pool = await asyncpg.create_pool(url, min_size=1, max_size=8)
            async with pool.acquire() as c:
                await c.execute(schema_sql)
            return pool
        except (OSError, asyncpg.PostgresError) as e:
            last = e
            await asyncio.sleep(2)
    raise RuntimeError(f"Postgres is not reachable: {last}")


def row(r) -> dict | None:
    if r is None:
        return None
    out = {}
    for k, v in dict(r).items():
        out[k] = v.isoformat() if hasattr(v, "isoformat") else v
    return out


def rows(rs) -> list[dict]:
    return [row(r) for r in rs]


# --- HTTP to other services and to the partners ---------------------------------------------------


class Http:
    """One client per service. It sends the correlation id and the X-Scenario header on. It maps transport
    errors and 5xx answers to a 502 problem that names the dependency."""

    def __init__(self, timeout: float = 8.0):
        self.client = httpx.AsyncClient(timeout=timeout)

    async def call(self, method: str, url: str, dependency: str, *, json_body=None, content: str | None = None,
                   headers: dict | None = None, params: dict | None = None, ok404: bool = False) -> httpx.Response:
        h = {"X-Correlation-Id": CID.get()}
        if SCENARIO.get():
            h["X-Scenario"] = SCENARIO.get()
        h.update(headers or {})
        try:
            r = await self.client.request(method, url, json=json_body, content=content, headers=h, params=params)
        except httpx.TimeoutException:
            raise Problem(504, "DEPENDENCY_TIMEOUT", f"{dependency} did not answer in time", extra={"dependency": dependency}) from None
        except httpx.HTTPError as e:
            raise Problem(502, "DEPENDENCY_UNAVAILABLE", f"{dependency} is not reachable",
                          f"{dependency}: {type(e).__name__}", extra={"dependency": dependency}) from None
        if r.status_code >= 500 or (r.status_code == 404 and not ok404 and dependency.endswith("(partner)")):
            raise Problem(502, "DEPENDENCY_ERROR", f"{dependency} answered HTTP {r.status_code}", extra={"dependency": dependency})
        return r

    async def close(self):
        await self.client.aclose()


# --- tokens ---------------------------------------------------------------------------------------

JWT_SECRET = env("JWT_SECRET", "dev-only-change-me")
TOKEN_ISSUER = "arcwell-portal"


def issue_token(sub: str, role: str, name: str, **claims) -> str:
    now = int(time.time())
    payload = {"iss": TOKEN_ISSUER, "sub": sub, "role": role, "name": name, "iat": now, "exp": now + 8 * 3600, **claims}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def read_token(request: Request, role: str | None = None) -> dict:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise Problem(401, "UNAUTHORIZED", "Sign in first")
    try:
        claims = jwt.decode(auth[7:], JWT_SECRET, algorithms=["HS256"], issuer=TOKEN_ISSUER)
    except jwt.PyJWTError:
        raise Problem(401, "UNAUTHORIZED", "The session expired. Sign in again.") from None
    if role and claims.get("role") != role:
        raise Problem(403, "FORBIDDEN", f"This page is for {role} accounts")
    return claims


def pwd_hash(password: str, salt: str) -> str:
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 2000).hex()


def pwd_ok(password: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    return pwd_hash(password, stored.split("$", 1)[0]) == stored


# --- Kafka (best effort: a service still answers when the event bus is down) ----------------------


class Bus:
    def __init__(self):
        self.producer = None

    async def start(self):
        brokers = env("KAFKA_BROKERS")
        if not brokers:
            return
        try:
            from aiokafka import AIOKafkaProducer

            self.producer = AIOKafkaProducer(bootstrap_servers=brokers, value_serializer=lambda v: json.dumps(v, default=str).encode())
            await asyncio.wait_for(self.producer.start(), 20)
        except Exception as e:  # noqa: BLE001
            log("WARN", "event bus not reachable; events are not published", error=repr(e))
            self.producer = None

    async def publish(self, topic: str, key: str, value: dict):
        if not self.producer:
            return False
        try:
            await self.producer.send_and_wait(topic, value, key=key.encode())
            return True
        except Exception as e:  # noqa: BLE001
            log("WARN", "publish failed", topic=topic, error=repr(e))
            return False

    async def stop(self):
        if self.producer:
            await self.producer.stop()


def cents(v: int | None) -> str:
    return f"{(v or 0) / 100:.2f}"
