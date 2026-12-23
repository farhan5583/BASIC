# Project Memory

Living record of architecture, decisions, implemented changes, and verification for the **History Calculator** SDLC learning project.

## Goal

Build the simplest possible full-stack web app (separate `frontend/` + `backend/` API + Postgres DB) to understand every component of the Software Development Life Cycle (SDLC) and deploy frontend and backend independently across multiple platforms.

## Folder Layout

```text
BASIC/
├── .venv/                    # Shared root Python 3.12.12 virtual environment
├── .gitignore                # Ignores .venv, .env, **/.env, __pycache__, *.pyc, node_modules, dist
├── backend/                  # Deploy independently to backend host (e.g. Render/Railway/Fly.io)
│   ├── .env.example          # Template for DATABASE_URL and FRONTEND_ORIGINS
│   ├── app.py                # FastAPI API, CORS, startup table creation, psycopg3 raw SQL
│   ├── check_db.py           # One-shot script to verify DB connection and create `calculations` table
│   ├── requirements.txt      # Minimal runtime dependencies
│   ├── requirements-dev.txt  # Test-only dependency (httpx)
│   └── test_app.py           # Offline unit + API tests (mocked DB)
├── frontend/                 # Deploy independently to static host (e.g. Vercel/Netlify/CF Pages)
│   ├── .env.example          # Template for VITE_API_URL
│   ├── index.html            # Vite HTML entry
│   ├── package.json          # react, react-dom, vite, @vitejs/plugin-react
│   ├── vite.config.js        # Runs dev server on port 3000 to match backend CORS
│   └── src/
│       ├── main.jsx          # React root mount
│       ├── App.jsx           # Calculator form, history table, fetch() calls
│       └── index.css         # Minimal base styles
└── docs/
    ├── agent.md              # Ponytail-style minimal-code rules
    └── memory.md             # This living log
```

## Stack & Decisions

| Layer | Choice | Why |
| :--- | :--- | :--- |
| Runtime | Python 3.12.12 (`.venv` at root) | Isolated, modern, broadly supported on cloud hosts |
| Backend | FastAPI + Uvicorn (`backend/`) | Minimal, readable, automatic Swagger UI at `/docs` |
| CORS | `CORSMiddleware` + `FRONTEND_ORIGINS` env var | Required because frontend and backend run on different origins |
| Database | Supabase Postgres via `psycopg[binary]` (raw SQL) | No ORM bloat, teaches real SQL, portable via `DATABASE_URL` |
| Config | `backend/.env` loaded via `python-dotenv` | Keeps secrets out of Git; works from root or `backend/` |
| Frontend | Minimal React 19 + Vite (`frontend/`) | Runs via `npm run dev` on port `3000`; `VITE_API_URL` env var for deploys |
| Tests | stdlib `unittest` + FastAPI `TestClient` (`httpx`) | Fast offline tests without touching live Supabase |
| Rules | `docs/agent.md` (Ponytail minimal-code rules) | Prevents unnecessary abstractions and bloat |

## Database Schema

```sql
CREATE TABLE IF NOT EXISTS calculations (
    id SERIAL PRIMARY KEY,
    a DOUBLE PRECISION NOT NULL,
    op TEXT NOT NULL CHECK (op IN ('+', '-', '*', '/')),
    b DOUBLE PRECISION NOT NULL,
    result DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

## API Contract

| Method & Path | Purpose | Status Codes |
| :--- | :--- | :--- |
| `GET /docs` | Interactive Swagger API docs | `200` |
| `GET /health` | App + DB health check (`SELECT 1`) | `200`, `503` |
| `GET /api/history` | Latest 50 calculations (newest first) | `200` |
| `POST /api/calculate` | Validate `{a, op, b}`, compute, insert, return row | `201`, `400`, `422` |
| `DELETE /api/history/{calc_id}` | Delete a calculation row | `200`, `404` |

## Local Commands

```bash
# 1. Configure backend secrets (first time)
cp backend/.env.example backend/.env  # paste your Supabase URI

# 2. Install dependencies into root .venv (already done during scaffold)
.venv/bin/pip install -r backend/requirements.txt -r backend/requirements-dev.txt

# 3. Run backend (http://127.0.0.1:8000) — inside activated venv
python backend/app.py  # or: cd backend && python app.py

# 4. Run frontend on port 3000 (matches backend CORS)
cd frontend && npm run dev

# 5. Run automated tests (offline, mocked DB)
.venv/bin/python -m unittest discover -s backend -v
```

## Changelog

- **2026-12-23 — Initial scaffold (separated frontend & backend)**
  - Created root `.venv` with Python `3.12.12`.
  - Split project into `backend/` (FastAPI + `psycopg3` + CORS + tests) and `frontend/` (static `index.html`).
  - Added `docs/agent.md` (Ponytail minimal-code rules) and `docs/memory.md`.
  - Updated `backend/app.py` to load `backend/.env` relative to `app.py` so it works regardless of cwd.
  - Verified Python version and passed all 11 offline unit/API tests.
- **2026-12-23 — Added `backend/check_db.py` & verified live Supabase DB**
  - Reuses `init_db()` and `get_conn()` from `backend/app.py` to create `calculations` and confirm row count.
  - URL-encoded special characters in the `DATABASE_URL` password inside `backend/.env`.
  - Live check succeeded: `Connected to 'postgres'. Table 'calculations' ready (0 rows).`
- **2026-12-23 — Added `uvicorn.run` entrypoint in `backend/app.py`**
  - Allows running `python app.py` (from `backend/`) or `python backend/app.py` (from root) with hot reload.
- **2026-12-23 — Replaced plain HTML frontend with minimal React + Vite**
  - Added `package.json`, `vite.config.js` (`port: 3000`), `frontend/.env.example`, `src/main.jsx`, `src/App.jsx`, `src/index.css`.
  - Reads backend base URL from `import.meta.env.VITE_API_URL` (defaults to `http://127.0.0.1:8000`).
  - Added `node_modules/` and `dist/` to `.gitignore`.
  - Installed dependencies (`0 vulnerabilities`) and verified `npm run build` succeeds (`dist/`).
- **2026-12-23 — Prettified React frontend (zero new dependencies)**
  - Styled card layout, focus rings, status banner, history count badge, empty state, submit loading state, mobile responsiveness, and `− × ÷` display symbols in `frontend/src/index.css` and `frontend/src/App.jsx`.
- **2026-12-23 — Added calculator keypad UI**
  - Replaced text inputs with dark readout + 4×5 button grid (`0–9`, `.`, `+ − × ÷`, `=`, `C`, `⌫`, `±`) in `frontend/src/App.jsx` and `frontend/src/index.css`, keeping the exact same backend API payload.
- **2026-12-23 — Fixed history table clipping with big numbers**
  - Used `table-layout: fixed`, fixed `Time` (`102px`) & `Delete` (`76px`) columns, `overflow-wrap: anywhere` on `.expr`/`.result`, `white-space: nowrap` on `.del-btn`, and `overflow-x: auto` on `.table-wrap`.
- **2026-12-23 — Liquid glass UI redesign (frontend only, zero new deps)**
  - Upgraded `frontend/src/index.css` & `frontend/src/App.jsx` to dark ambient mesh + frosted glass two-pane layout (calculator + scrollable history cards with pinned SVG delete button, live sync pill, luminous gradient operator/`=` keys). Zero backend changes.
- **2026-12-23 — Added Light/Dark/System theme toggle, logo, favicon & renamed heading**
  - Added `frontend/public/logo.svg` (reused as header logo and browser tab favicon in `frontend/index.html`).
  - Renamed heading and page title to **Simple Calculator**.
  - Added Light / Dark / System glass toggle (`localStorage` + `prefers-color-scheme` listener) with full light-mode glass palette in `frontend/src/index.css`.
- **2026-12-23 — Full multi-device responsiveness**
  - Added `viewport-fit=cover`, safe-area padding, `100dvh`, `overflow-x: clip`, fluid `clamp()` sizing, `touch-action: manipulation`, and tuned breakpoints for ultrawide monitors (`>= 1440px`), tablets (`<= 859px`), phones (`<= 520px`), ultra-narrow phones (`<= 380px`, icon-only theme switcher), and short landscape phones.
- **2026-12-23 — Added 2s delete confirmation toast**
  - Deleting a history row now shows a frosted glass side toast (`Deleted <expr>`) for `2000ms` using `useRef` timer cleanup in `frontend/src/App.jsx` and `frontend/src/index.css`.

## Deployment Notes

*(To be filled in as we deploy each folder to different platforms.)*
- **Backend:** Set platform root directory to `backend/`. Add `DATABASE_URL` (Supabase Session pooler port `5432`, or Transaction pooler port `6543`—both work with `prepare_threshold=None`) and `FRONTEND_ORIGINS` (your deployed frontend URL, no trailing slash).
- **Frontend:** Deploy `frontend/` (build command `npm run build`, output dir `dist`). Set `VITE_API_URL` to your deployed backend URL (no trailing slash).
- **Security:** Never commit `backend/.env` or expose DB credentials in `frontend/` or `docs/memory.md`.
