# FaceFinder AI — Backend (`backend/`)

FastAPI + SQLAlchemy + Alembic + OpenCV (`YuNet` + `SFace`) + PostgreSQL (`pgvector`) + Supabase Storage service.

## Structure

- `app/main.py` — FastAPI application entrypoint and CORS setup
- `app/core/` — Settings (`config.py`), CSRF/session helpers (`auth.py`), encryption, rate limiting
- `app/api/` — Route handlers (`/api/v1/public/*`, `/api/v1/admin/*`, `/health`, etc.)
- `app/models/` — SQLAlchemy + `pgvector` models
- `app/services/` — Google Drive sync, recursive shared folder indexing, face detection/alignment, selfie search
- `alembic/` — Database migrations
- `tests/` — Pytest test suite

## Setup

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

Edit `backend/.env` with your PostgreSQL/Supabase `DATABASE_URL`, `GOOGLE_API_KEY`, `SUPABASE_URL`, and `SUPABASE_SERVICE_ROLE_KEY`.

## Database Migrations

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

## Run API Server

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## Run Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_simple_share_link.py tests/test_security_audit.py -v
```
