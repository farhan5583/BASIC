# Simple Calculator

A minimal full-stack web app built to practice the complete Software Development Life Cycle (SDLC)—from UI, REST API, and Postgres schema design to authentication, RBAC, security hardening, migrations, pooling, Redis caching, testing, Docker, CI/CD, and cloud deployment.

**Live demo (Render Free Tier):**
- Frontend: https://simple-calculator-ui.onrender.com
- Backend API: https://simple-calculator-api-i1oq.onrender.com (`/docs` for Swagger UI, `/ready` for DB status)

*(Free web services sleep after 15 minutes idle; the first request may take ~30–60s to wake up.)*

---

## Architecture

```text
React + Vite (frontend/) ──/api/* (same-origin proxy/rewrite)──▶ FastAPI (backend/)
                                                                     ├── Supabase Postgres (psycopg3 + pool)
                                                                     └── Upstash Redis (optional cache & rate limit)
```

---

## Key Features

- **Calculator & UI:** Glassmorphism keypad (`0–9`, `.`, `+ − × ÷`, `=`, `C`, `⌫`, `±`), Light / Dark / System mode, responsive mobile-to-monitor layout, loading skeletons, action spinners, and delete confirmation toasts.
- **API & Data:** FastAPI with Pydantic `response_model` schemas, parameterized raw SQL (`psycopg3`), connection pooling (`psycopg-pool`), numbered transactional SQL migrations (`backend/migrations/` + `migrate.py`), pagination (`?limit=&offset=`), and operator filtering (`?op=`).
- **Authentication & Sessions:** Argon2 password hashing (`pwdlib`), `15m` JWT access cookie + `7d` SHA-256-hashed refresh token cookie (`HttpOnly`, `SameSite=Lax`, `Path=/api/auth`), atomic rotation with reuse detection, `Logout`, and **Log out from all devices**.
- **Authorization & Admin Mode:** Row-level ownership on calculations (`401`/`403`/`404`) and 3-tier RBAC (`user` < `admin` < `superadmin`). Admins view global stats, manage users, promote/demote `user` ↔ `admin`, and browse the append-only audit log (`ON DELETE SET NULL` + email snapshots). `superadmin` is only assignable directly in Postgres.
- **Security & Performance:** Sliding-window / Redis-backed auth rate limiting (`429` + `Retry-After`), `30s` Redis TTL cache on `/api/admin/stats` (`X-Cache: HIT | MISS | BYPASS`) with write invalidation, security headers (`nosniff`, `DENY`, `no-referrer`), safe global `500` handler, `X-Request-ID` tracing, and structured JSON request logs.
- **Probes, Testing & CI/CD:** Separate `/health` (liveness) and `/ready` (readiness), 38 mocked unit tests + coverage, real Postgres integration tests (`TEST_DATABASE_URL`), Playwright E2E browser test, `backend/Dockerfile` (non-root), `docker-compose.yml`, and GitHub Actions CI running `backend`, `frontend`, `docker`, and `e2e`.

---

## Project Structure

```text
├── .github/workflows/ci.yml   # GitHub Actions: backend, frontend, docker, e2e
├── docker-compose.yml         # Local Postgres 16 + Redis 7 + backend
├── backend/
│   ├── app.py                 # FastAPI app, auth, RBAC, pooling, Redis, logging
│   ├── migrate.py             # Idempotent SQL migration runner
│   ├── migrations/            # 001_init.sql .. 005_audit_logs.sql
│   ├── Dockerfile             # python:3.12-slim non-root container
│   ├── requirements.txt       # Runtime dependencies
│   ├── requirements-dev.txt   # Test/coverage dependencies
│   ├── test_app.py            # Offline unit/API tests (mocked DB/Redis)
│   ├── test_integration.py    # Real Postgres tests (gated by TEST_DATABASE_URL)
│   └── .env.example           # Required/optional env vars template
└── frontend/
    ├── src/App.jsx            # Auth, calculator, paginated history, admin panel
    ├── src/index.css          # Glass UI, Light/Dark/System themes, responsive CSS
    ├── public/logo.svg        # App logo & browser tab favicon
    ├── vite.config.js         # Dev server (port 3000) + /api proxy
    ├── playwright.config.js   # Headless Chromium E2E config
    └── e2e/app.spec.js        # End-to-end user journey test
```

---

## Run Locally

### Option 1 — Python + Node
```bash
# 1. Backend setup (Python 3.12)
python3.12 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt -r backend/requirements-dev.txt
cp backend/.env.example backend/.env   # set DATABASE_URL (URL-encode special chars) and JWT_SECRET
                                       # set COOKIE_SECURE=false for local HTTP; REDIS_URL is optional

# 2. Apply SQL migrations
.venv/bin/python backend/migrate.py

# 3. Start backend (http://127.0.0.1:8000)
.venv/bin/python backend/app.py

# 4. Start frontend in a second terminal (http://localhost:3000)
cd frontend && npm install && npm run dev
```

*(To promote your account to `superadmin`, run once in Postgres: `UPDATE users SET role = 'superadmin' WHERE email = 'you@example.com';`)*

### Option 2 — Docker Compose (backend + Postgres + Redis)
```bash
docker compose up --build
```
Then run `cd frontend && npm install && npm run dev` in a second terminal.

---

## Tests & CI

```bash
# Backend unit tests + coverage
.venv/bin/coverage run --source=backend -m unittest discover -s backend -p "test_app.py" -v
.venv/bin/coverage report -m backend/app.py backend/migrate.py

# Real Postgres integration tests (NEVER point at production!)
TEST_DATABASE_URL=postgresql://... .venv/bin/python -m unittest discover -s backend -p "test_integration.py" -v

# Playwright E2E (with local backend & frontend running)
cd frontend && npx playwright install chromium && npm run test:e2e
```

GitHub Actions (`.github/workflows/ci.yml`) runs all of these automatically on every push and PR to `dev` and `main`, using a throwaway `postgres:16` service container.

---

## Deploy on Any Platform

Deploy `backend/` and `frontend/` independently:

- **Backend (`backend/`):**
  - *Native Python (Render / Railway / PaaS):* Build `pip install -r requirements.txt && python migrate.py`, Start `uvicorn app:app --host 0.0.0.0 --port $PORT`, Health check `/health`.
  - *Docker (Fly.io / Railway / VPS / Cloud Run):* Build directly from `backend/Dockerfile` and run `python migrate.py` on release/startup.
  - **Env vars:** `DATABASE_URL` (required, URL-encoded password), `JWT_SECRET` (required, 32-byte random hex), `FRONTEND_ORIGINS` (exact origin, no trailing slash), `COOKIE_SECURE=true`, `REDIS_URL` (optional).
- **Frontend (`frontend/` — Render Static Site / Vercel / Cloudflare Pages / Netlify):**
  - Build command `npm install && npm run build`, Publish directory `dist`.
  - **Recommended same-origin setup (for `HttpOnly; SameSite=Lax` cookies):** add a rewrite rule forwarding `/api/*` → `https://<your-backend>/api/*` and leave `VITE_API_URL` empty.
  - *(If not using a rewrite, set `VITE_API_URL=https://<your-backend>` with no trailing slash before building.)*
