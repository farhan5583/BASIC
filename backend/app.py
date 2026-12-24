from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import math
import operator
import os
from pathlib import Path
import time
from typing import Literal

from dotenv import load_dotenv
from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import jwt
import psycopg
from psycopg.rows import dict_row
from pwdlib import PasswordHash
from pydantic import BaseModel, Field

load_dotenv(Path(__file__).parent / ".env")

OPS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
}

JWT_ALGO = "HS256"
TOKEN_EXPIRE_MINUTES = 60
AUTH_COOKIE = "access_token"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true").lower() == "true"
RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW = 60
_auth_hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
password_hash = PasswordHash.recommended()


def check_rate_limit(request: Request) -> None:
    fwd = request.headers.get("x-forwarded-for", "")
    ip = fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")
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

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin', 'superadmin')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'user'
    CHECK (role IN ('user', 'admin', 'superadmin'));

CREATE TABLE IF NOT EXISTS calculations (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    a DOUBLE PRECISION NOT NULL,
    op TEXT NOT NULL CHECK (op IN ('+', '-', '*', '/')),
    b DOUBLE PRECISION NOT NULL,
    result DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE calculations
    ADD COLUMN IF NOT EXISTS user_id INTEGER
    REFERENCES users(id) ON DELETE CASCADE;
"""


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


def get_conn() -> psycopg.Connection:
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    # prepare_threshold=None works with both Supabase Session (5432) and Transaction (6543) poolers.
    return psycopg.connect(url, row_factory=dict_row, prepare_threshold=None)


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(SCHEMA_SQL)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if os.getenv("DATABASE_URL"):
        try:
            init_db()
        except Exception as exc:
            print(f"Warning: could not initialize database on startup: {exc}")
    else:
        print("Warning: DATABASE_URL is not set; database endpoints will return 503.")
    yield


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
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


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


@app.post("/api/auth/register", status_code=201)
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
        return row
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="Email already registered")
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/auth/login")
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
        token = create_access_token(row["id"], row["email"])
        response.set_cookie(
            key=AUTH_COOKIE,
            value=token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite="lax",
            max_age=TOKEN_EXPIRE_MINUTES * 60,
            path="/",
        )
        return {"user": {"id": row["id"], "email": row["email"], "role": row["role"]}}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(
        key=AUTH_COOKIE,
        path="/",
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
    )
    return {"status": "ok"}


@app.get("/api/auth/me")
def me(user: dict = Depends(get_current_user)):
    return user


@app.get("/api/history")
def list_history(user: dict = Depends(get_current_user)):
    try:
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT id, a, op, b, result, created_at "
                "FROM calculations WHERE user_id = %s "
                "ORDER BY id DESC LIMIT 50",
                (user["id"],),
            ).fetchall()
        return rows
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/calculate", status_code=201)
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
    return {"deleted": calc_id}


@app.get("/api/admin/stats")
def admin_stats(_: dict = Depends(require_admin)):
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
        return row
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/api/admin/users")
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


@app.patch("/api/admin/users/{user_id}/role")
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
                "SELECT id, role FROM users WHERE id = %s",
                (user_id,),
            ).fetchone()
            if target is None:
                raise HTTPException(status_code=404, detail="User not found")
            enforce_can_manage(actor, target)
            conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
        return {"deleted": user_id}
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
