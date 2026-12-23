from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import math
import operator
import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException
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
password_hash = PasswordHash.recommended()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS calculations (
    id SERIAL PRIMARY KEY,
    a DOUBLE PRECISION NOT NULL,
    op TEXT NOT NULL CHECK (op IN ('+', '-', '*', '/')),
    b DOUBLE PRECISION NOT NULL,
    result DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


class CalcIn(BaseModel):
    a: float = Field(allow_inf_nan=False)
    op: Literal["+", "-", "*", "/"]
    b: float = Field(allow_inf_nan=False)


class AuthIn(BaseModel):
    email: str
    password: str = Field(min_length=6, max_length=128)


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


def get_current_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Not authenticated")
    token = authorization.removeprefix("Bearer ").strip()
    try:
        payload = jwt.decode(token, get_jwt_secret(), algorithms=[JWT_ALGO])
        return {"id": int(payload["sub"]), "email": payload["email"]}
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired token")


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
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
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


@app.post("/api/auth/register", status_code=201)
def register(payload: AuthIn):
    email = normalize_email(payload.email)
    pw_hash = password_hash.hash(payload.password)
    try:
        with get_conn() as conn:
            row = conn.execute(
                "INSERT INTO users (email, password_hash) "
                "VALUES (%s, %s) RETURNING id, email",
                (email, pw_hash),
            ).fetchone()
        return row
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="Email already registered")
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/auth/login")
def login(payload: AuthIn):
    email = normalize_email(payload.email)
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT id, email, password_hash FROM users WHERE email = %s",
                (email,),
            ).fetchone()
        if row is None or not password_hash.verify(payload.password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email or password")
        token = create_access_token(row["id"], row["email"])
        return {
            "access_token": token,
            "token_type": "bearer",
            "user": {"id": row["id"], "email": row["email"]},
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/api/auth/me")
def me(user: dict = Depends(get_current_user)):
    return user


@app.get("/api/history")
def list_history():
    try:
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT id, a, op, b, result, created_at "
                "FROM calculations ORDER BY id DESC LIMIT 50"
            ).fetchall()
        return rows
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/calculate", status_code=201)
def calculate(payload: CalcIn):
    try:
        result = compute(payload.a, payload.op, payload.b)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        with get_conn() as conn:
            row = conn.execute(
                "INSERT INTO calculations (a, op, b, result) "
                "VALUES (%s, %s, %s, %s) "
                "RETURNING id, a, op, b, result, created_at",
                (payload.a, payload.op, payload.b, result),
            ).fetchone()
        return row
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.delete("/api/history/{calc_id}")
def delete_calculation(calc_id: int):
    try:
        with get_conn() as conn:
            row = conn.execute(
                "DELETE FROM calculations WHERE id = %s RETURNING id",
                (calc_id,),
            ).fetchone()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if row is None:
        raise HTTPException(status_code=404, detail="Calculation not found")
    return {"deleted": calc_id}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app:app",
        host="127.0.0.1",
        port=int(os.getenv("PORT", "8000")),
        reload=True,
        app_dir=str(Path(__file__).parent),
    )
