from contextlib import asynccontextmanager
import math
import operator
import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

load_dotenv(Path(__file__).parent / ".env")

OPS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
}

SCHEMA_SQL = """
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
    allow_headers=["Content-Type"],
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
