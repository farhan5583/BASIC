from collections import defaultdict, deque
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import operator
import os
from pathlib import Path
import secrets
import time
from typing import Literal
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import jwt
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pwdlib import PasswordHash
from pydantic import BaseModel, Field
import redis

load_dotenv(Path(__file__).parent / ".env")

OPS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
}

JWT_ALGO = "HS256"
TOKEN_EXPIRE_MINUTES = 15
REFRESH_EXPIRE_DAYS = 7
AUTH_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true").lower() == "true"
RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW = 60
STATS_CACHE_KEY = "cache:admin:stats"
STATS_CACHE_TTL = 30
_auth_hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
redis_client: redis.Redis | None = None
password_hash = PasswordHash.recommended()


def invalidate_stats_cache() -> None:
    if redis_client is None:
        return
    try:
        redis_client.delete(STATS_CACHE_KEY)
    except redis.RedisError:
        log_json("redis_error", op="invalidate_stats")


def check_rate_limit(request: Request) -> None:
    fwd = request.headers.get("x-forwarded-for", "")
    ip = fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")
    if redis_client is not None:
        try:
            key = f"rl:{request.url.path}:{ip}"
            count = redis_client.incr(key)
            ttl = redis_client.ttl(key) if count > 1 else -1
            if count == 1 or ttl == -1:
                redis_client.expire(key, RATE_LIMIT_WINDOW)
                ttl = RATE_LIMIT_WINDOW
            if count > RATE_LIMIT_MAX:
                retry = max(1, ttl)
                raise HTTPException(
                    status_code=429,
                    detail=f"Too many attempts. Try again in {retry} seconds.",
                    headers={"Retry-After": str(retry)},
                )
            return
        except redis.RedisError:
            log_json("redis_error", op="rate_limit_fallback")
    now = time.monotonic()
    bucket = _auth_hits[(ip, request.url.path)]
    while bucket and now - bucket[0] >= RATE_LIMIT_WINDOW:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_MAX:
        retry = max(1, math.ceil(RATE_LIMIT_WINDOW - (now - bucket[0])))
        raise HTTPException(
            status_code=429,
            detail=f"Too many attempts. Try again in {retry} seconds.",
            headers={"Retry-After": str(retry)},
        )
    bucket.append(now)


class CalcIn(BaseModel):
    a: float = Field(allow_inf_nan=False)
    op: Literal["+", "-", "*", "/"]
    b: float = Field(allow_inf_nan=False)


class AuthIn(BaseModel):
    email: str
    password: str = Field(min_length=6, max_length=128)


class RoleIn(BaseModel):
    # superadmin can only be assigned directly in Postgres, never via API.
    role: Literal["user", "admin"]


class UserOut(BaseModel):
    id: int
    email: str
    role: str


class LoginOut(BaseModel):
    user: UserOut


class CalcOut(BaseModel):
    id: int
    a: float
    op: str
    b: float
    result: float
    created_at: datetime


class HistoryPageOut(BaseModel):
    items: list[CalcOut]
    total: int
    limit: int
    offset: int
    has_more: bool


class StatsOut(BaseModel):
    total_users: int
    total_calculations: int
    calculations_today: int
    top_operator: str | None


class AdminUserOut(UserOut):
    created_at: datetime
    calc_count: int


class AuditLogOut(BaseModel):
    id: int
    actor_id: int | None
    actor_email: str
    action: str
    target_id: int | None
    target_email: str | None
    details: dict
    created_at: datetime


def write_audit(conn, actor: dict, action: str, target: dict, details: dict) -> None:
    conn.execute(
        "INSERT INTO audit_logs (actor_id, actor_email, action, target_id, target_email, details) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (
            actor["id"],
            actor["email"],
            action,
            target["id"],
            target["email"],
            Jsonb(details),
        ),
    )


def log_json(event: str, **fields) -> None:
    print(json.dumps({"event": event, **fields}, separators=(",", ":")), flush=True)


def normalize_email(raw: str) -> str:
    email = raw.strip().lower()
    parts = email.split("@")
    if len(parts) != 2 or not parts[0] or " " in email or "." not in parts[1]:
        raise HTTPException(status_code=400, detail="Invalid email address")
    return email


def get_jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET")
    if not secret:
        raise RuntimeError("JWT_SECRET is not set")
    return secret


def create_access_token(user_id: int, email: str) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=TOKEN_EXPIRE_MINUTES)
    return jwt.encode(
        {"sub": str(user_id), "email": email, "exp": exp},
        get_jwt_secret(),
        algorithm=JWT_ALGO,
    )


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue_refresh_token(conn, user_id: int) -> str:
    raw = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(days=REFRESH_EXPIRE_DAYS)
    conn.execute(
        "INSERT INTO refresh_tokens (user_id, token_hash, expires_at) "
        "VALUES (%s, %s, %s)",
        (user_id, hash_token(raw), expires_at),
    )
    return raw


def set_auth_cookies(response: Response, user_id: int, email: str, refresh_raw: str) -> None:
    response.set_cookie(
        key=AUTH_COOKIE,
        value=create_access_token(user_id, email),
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        max_age=TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=refresh_raw,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        max_age=REFRESH_EXPIRE_DAYS * 86400,
        path="/api/auth",
    )


def clear_auth_cookies(response: Response) -> None:
    for key, path in ((AUTH_COOKIE, "/"), (REFRESH_COOKIE, "/api/auth")):
        response.delete_cookie(
            key=key,
            path=path,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite="lax",
        )


def get_current_user(
    access_token: str | None = Cookie(default=None, alias=AUTH_COOKIE),
    authorization: str | None = Header(default=None),
) -> dict:
    token = access_token
    if not token and authorization and authorization.startswith("Bearer "):
        token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = jwt.decode(token, get_jwt_secret(), algorithms=[JWT_ALGO])
        user_id = int(payload["sub"])
        with get_conn() as conn:
            row = conn.execute(
                "SELECT id, email, role FROM users WHERE id = %s",
                (user_id,),
            ).fetchone()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    if row is None:
        raise HTTPException(status_code=401, detail="User no longer exists")
    return row


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] not in ("admin", "superadmin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def enforce_can_manage(actor: dict, target: dict) -> None:
    if target["role"] == "superadmin":
        raise HTTPException(status_code=403, detail="Cannot modify a superadmin")
    if target["role"] == "admin" and actor["role"] != "superadmin":
        raise HTTPException(status_code=403, detail="Only superadmin can manage admins")


def compute(a: float, op: str, b: float) -> float:
    if op not in OPS:
        raise ValueError("Unsupported operator")
    if op == "/" and b == 0:
        raise ValueError("Cannot divide by zero")
    result = OPS[op](a, b)
    if not math.isfinite(result):
        raise ValueError("Result is out of range")
    return result


pool: ConnectionPool | None = None


@contextmanager
def get_conn():
    if pool is None:
        raise RuntimeError("Database pool is not initialized")
    with pool.connection() as conn:
        yield conn


@asynccontextmanager
async def lifespan(_: FastAPI):
    global pool, redis_client
    url = os.getenv("DATABASE_URL")
    if url:
        # prepare_threshold=None works with both Supabase Session (5432) and Transaction (6543) poolers.
        pool = ConnectionPool(
            url,
            min_size=1,
            max_size=5,
            kwargs={"row_factory": dict_row, "prepare_threshold": None},
            open=False,
        )
        pool.open()
    else:
        print("Warning: DATABASE_URL is not set; database endpoints will return 503.")
    redis_url = os.getenv("REDIS_URL")
    if redis_url:
        redis_client = redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
    try:
        yield
    finally:
        if pool is not None:
            pool.close()
            pool = None
        if redis_client is not None:
            redis_client.close()
            redis_client = None


app = FastAPI(title="History Calculator API", lifespan=lifespan)

origins = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid4().hex[:12]
    request.state.request_id = request_id
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - start) * 1000, 1)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path != "/health":
        log_json(
            "http_request",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=duration_ms,
        )
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    req_id = getattr(request.state, "request_id", None) or uuid4().hex[:12]
    log_json(
        "unhandled_error",
        request_id=req_id,
        path=request.url.path,
        error_type=type(exc).__name__,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": req_id},
        headers={
            "X-Request-ID": req_id,
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "database": "connected"}
    except Exception:
        return JSONResponse(
            {"status": "error", "database": "unavailable"},
            status_code=503,
        )


@app.post("/api/auth/register", status_code=201, response_model=UserOut)
def register(payload: AuthIn, request: Request):
    check_rate_limit(request)
    email = normalize_email(payload.email)
    pw_hash = password_hash.hash(payload.password)
    try:
        with get_conn() as conn:
            row = conn.execute(
                "INSERT INTO users (email, password_hash) "
                "VALUES (%s, %s) RETURNING id, email, role",
                (email, pw_hash),
            ).fetchone()
        invalidate_stats_cache()
        return row
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="Email already registered")
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/auth/login", response_model=LoginOut)
def login(payload: AuthIn, request: Request, response: Response):
    check_rate_limit(request)
    email = normalize_email(payload.email)
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT id, email, role, password_hash FROM users WHERE email = %s",
                (email,),
            ).fetchone()
            if row is None or not password_hash.verify(payload.password, row["password_hash"]):
                raise HTTPException(status_code=401, detail="Invalid email or password")
            refresh_raw = issue_refresh_token(conn, row["id"])
        set_auth_cookies(response, row["id"], row["email"], refresh_raw)
        return {"user": {"id": row["id"], "email": row["email"], "role": row["role"]}}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/auth/refresh", response_model=LoginOut)
def refresh(
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
):
    if not refresh_token:
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Missing refresh token")
    token_hash = hash_token(refresh_token)
    reused = False
    expired = False
    missing = False
    user_info = None
    new_refresh = None
    try:
        with get_conn() as conn:
            row = conn.execute(
                """
                SELECT rt.id, rt.user_id, rt.expires_at, rt.revoked_at,
                       u.email, u.role
                FROM refresh_tokens rt
                JOIN users u ON u.id = rt.user_id
                WHERE rt.token_hash = %s
                FOR UPDATE OF rt
                """,
                (token_hash,),
            ).fetchone()
            if row is None:
                missing = True
            elif row["revoked_at"] is not None:
                # Reuse of a rotated/revoked token signals theft: revoke all user sessions.
                conn.execute(
                    "UPDATE refresh_tokens SET revoked_at = NOW() "
                    "WHERE user_id = %s AND revoked_at IS NULL",
                    (row["user_id"],),
                )
                reused = True
            elif row["expires_at"] <= datetime.now(timezone.utc):
                conn.execute(
                    "UPDATE refresh_tokens SET revoked_at = NOW() WHERE id = %s",
                    (row["id"],),
                )
                expired = True
            else:
                conn.execute(
                    "UPDATE refresh_tokens SET revoked_at = NOW() WHERE id = %s",
                    (row["id"],),
                )
                new_refresh = issue_refresh_token(conn, row["user_id"])
                user_info = {
                    "id": row["user_id"],
                    "email": row["email"],
                    "role": row["role"],
                }
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if missing or reused or expired:
        clear_auth_cookies(response)
        detail = (
            "Refresh token reused; all sessions revoked"
            if reused
            else "Refresh token expired"
            if expired
            else "Invalid refresh token"
        )
        raise HTTPException(status_code=401, detail=detail)

    set_auth_cookies(response, user_info["id"], user_info["email"], new_refresh)
    return {"user": user_info}


@app.post("/api/auth/logout")
def logout(
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
):
    if refresh_token:
        try:
            with get_conn() as conn:
                conn.execute(
                    "UPDATE refresh_tokens SET revoked_at = NOW() "
                    "WHERE token_hash = %s AND revoked_at IS NULL",
                    (hash_token(refresh_token),),
                )
        except RuntimeError:
            pass
    clear_auth_cookies(response)
    return {"status": "ok"}


@app.post("/api/auth/logout-all")
def logout_all(response: Response, user: dict = Depends(get_current_user)):
    try:
        with get_conn() as conn:
            conn.execute(
                "UPDATE refresh_tokens SET revoked_at = NOW() "
                "WHERE user_id = %s AND revoked_at IS NULL",
                (user["id"],),
            )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    clear_auth_cookies(response)
    return {"status": "ok"}


@app.get("/api/auth/me", response_model=UserOut)
def me(user: dict = Depends(get_current_user)):
    return user


@app.get("/api/history", response_model=HistoryPageOut)
def list_history(
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    op: Literal["+", "-", "*", "/"] | None = None,
    user: dict = Depends(get_current_user),
):
    where = "WHERE user_id = %s"
    params: list = [user["id"]]
    if op is not None:
        where += " AND op = %s"
        params.append(op)
    try:
        with get_conn() as conn:
            total = conn.execute(
                f"SELECT COUNT(*)::int AS total FROM calculations {where}",
                tuple(params),
            ).fetchone()["total"]
            rows = conn.execute(
                f"SELECT id, a, op, b, result, created_at "
                f"FROM calculations {where} "
                "ORDER BY id DESC LIMIT %s OFFSET %s",
                (*params, limit, offset),
            ).fetchall()
        return {
            "items": rows,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(rows) < total,
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/calculate", status_code=201, response_model=CalcOut)
def calculate(payload: CalcIn, user: dict = Depends(get_current_user)):
    try:
        result = compute(payload.a, payload.op, payload.b)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        with get_conn() as conn:
            row = conn.execute(
                "INSERT INTO calculations (user_id, a, op, b, result) "
                "VALUES (%s, %s, %s, %s, %s) "
                "RETURNING id, a, op, b, result, created_at",
                (user["id"], payload.a, payload.op, payload.b, result),
            ).fetchone()
        invalidate_stats_cache()
        return row
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.delete("/api/history/{calc_id}")
def delete_calculation(calc_id: int, user: dict = Depends(get_current_user)):
    try:
        with get_conn() as conn:
            row = conn.execute(
                "DELETE FROM calculations WHERE id = %s AND user_id = %s RETURNING id",
                (calc_id, user["id"]),
            ).fetchone()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if row is None:
        raise HTTPException(status_code=404, detail="Calculation not found")
    invalidate_stats_cache()
    return {"deleted": calc_id}


@app.get("/api/admin/stats", response_model=StatsOut)
def admin_stats(response: Response, _: dict = Depends(require_admin)):
    if redis_client is not None:
        try:
            cached = redis_client.get(STATS_CACHE_KEY)
            if cached is not None:
                response.headers["X-Cache"] = "HIT"
                return json.loads(cached)
        except redis.RedisError:
            log_json("redis_error", op="stats_get")
    try:
        with get_conn() as conn:
            row = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*)::int FROM users) AS total_users,
                    (SELECT COUNT(*)::int FROM calculations) AS total_calculations,
                    (SELECT COUNT(*)::int FROM calculations
                     WHERE created_at >= CURRENT_DATE) AS calculations_today,
                    (SELECT op FROM calculations
                     GROUP BY op ORDER BY COUNT(*) DESC LIMIT 1) AS top_operator
                """
            ).fetchone()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if redis_client is not None:
        try:
            redis_client.setex(STATS_CACHE_KEY, STATS_CACHE_TTL, json.dumps(row))
            response.headers["X-Cache"] = "MISS"
        except redis.RedisError:
            log_json("redis_error", op="stats_set")
            response.headers["X-Cache"] = "BYPASS"
    else:
        response.headers["X-Cache"] = "BYPASS"
    return row


@app.get("/api/admin/users", response_model=list[AdminUserOut])
def admin_list_users(_: dict = Depends(require_admin)):
    try:
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT u.id, u.email, u.role, u.created_at,
                       COUNT(c.id)::int AS calc_count
                FROM users u
                LEFT JOIN calculations c ON c.user_id = u.id
                GROUP BY u.id
                ORDER BY u.id ASC
                """
            ).fetchall()
        return rows
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.patch("/api/admin/users/{user_id}/role", response_model=UserOut)
def admin_set_role(
    user_id: int, payload: RoleIn, actor: dict = Depends(require_admin)
):
    if user_id == actor["id"]:
        raise HTTPException(status_code=400, detail="Cannot change your own role")
    try:
        with get_conn() as conn:
            target = conn.execute(
                "SELECT id, email, role FROM users WHERE id = %s",
                (user_id,),
            ).fetchone()
            if target is None:
                raise HTTPException(status_code=404, detail="User not found")
            enforce_can_manage(actor, target)
            updated = conn.execute(
                "UPDATE users SET role = %s WHERE id = %s RETURNING id, email, role",
                (payload.role, user_id),
            ).fetchone()
            if target["role"] != payload.role:
                write_audit(
                    conn,
                    actor,
                    "role_changed",
                    target,
                    {"from": target["role"], "to": payload.role},
                )
        return updated
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int, actor: dict = Depends(require_admin)):
    if user_id == actor["id"]:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")
    try:
        with get_conn() as conn:
            target = conn.execute(
                "SELECT id, email, role FROM users WHERE id = %s",
                (user_id,),
            ).fetchone()
            if target is None:
                raise HTTPException(status_code=404, detail="User not found")
            enforce_can_manage(actor, target)
            write_audit(conn, actor, "user_deleted", target, {"role": target["role"]})
            conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
        invalidate_stats_cache()
        return {"deleted": user_id}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/api/admin/audit", response_model=list[AuditLogOut])
def admin_audit_logs(
    limit: int = Query(default=20, ge=1, le=100),
    _: dict = Depends(require_admin),
):
    try:
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT id, actor_id, actor_email, action, target_id, target_email, "
                "details, created_at FROM audit_logs ORDER BY id DESC LIMIT %s",
                (limit,),
            ).fetchall()
        return rows
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app:app",
        host="127.0.0.1",
        port=int(os.getenv("PORT", "8000")),
        reload=True,
        app_dir=str(Path(__file__).parent),
    )
