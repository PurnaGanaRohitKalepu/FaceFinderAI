# FaceFinder AI

Event & wedding photo finder built with a **Next.js** frontend (`frontend/`) and a **FastAPI** + **OpenCV (`YuNet` + `SFace`)** + **Supabase (`pgvector` + Storage)** backend (`backend/`).

## Project Structure

```text
.
├── .gitignore
├── README.md
├── render.yaml                  # Render Blueprint for backend/
├── backend/                     # Python FastAPI backend + AI face recognition
│   ├── .dockerignore
│   ├── .env.example
│   ├── Dockerfile
│   ├── Procfile
│   ├── railway.toml
│   ├── README.md
│   ├── alembic/
│   ├── app/
│   └── tests/
└── frontend/                    # Next.js frontend (TypeScript + Tailwind CSS)
    ├── .env.local.example
    ├── README.md
    ├── next.config.ts
    ├── vercel.json
    └── src/
```

## Local Development

- **Backend**: see [backend/README.md](backend/README.md)
- **Frontend**: see [frontend/README.md](frontend/README.md)

## Production Deployment (Supabase + Render/Railway + Vercel)

### 1. Database & Storage (Supabase)
1. Ensure your Supabase project has `pgvector` enabled (`CREATE EXTENSION IF NOT EXISTS vector;`) and a Storage bucket named `selfie-images` (with folder `selfie images`).
2. Copy the Supabase Session Pooler connection string (`postgresql+psycopg://postgres.<project-ref>:<encoded-password>@aws-...pooler.supabase.com:5432/postgres?sslmode=require`).

### 2. Deploy Backend (`backend/`) to Render or Railway
- **Render**:
  1. Connect your repository as a Web Service (or Blueprint using `render.yaml`) with **Root Directory** = `backend`.
  2. **Build Command**: `pip install -r requirements.txt` (or use `Dockerfile`).
  3. **Pre-Deploy Command**: `alembic upgrade head`.
  4. **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
  5. **Health Check Path**: `/health`.
- **Railway**:
  1. Create a service from your repository with **Root Directory** = `backend` (uses `backend/Dockerfile` and `backend/railway.toml`).
- **Backend Environment Variables**:
  - `APP_ENV=production`
  - `DATABASE_URL=<your-supabase-postgres-uri>`
  - `SUPABASE_URL=https://<project-ref>.supabase.co`
  - `SUPABASE_SERVICE_ROLE_KEY=<your-service-role-key>`
  - `SUPABASE_STORAGE_BUCKET=selfie-images`
  - `SUPABASE_STORAGE_FOLDER=selfie images`
  - `SELFIE_MAX_STORED_IMAGES=100`
  - `SELFIE_PRUNE_COUNT=10`
  - `GOOGLE_API_KEY=<your-google-drive-api-key>`
  - `FACE_DETECTION_SCORE_THRESHOLD=0.6`
  - `FACE_SIMILARITY_THRESHOLD=0.48`
  - `TOKEN_ENCRYPTION_KEY=<32-byte-fernet-key>`
  - `FRONTEND_URL=https://<your-vercel-domain>`
  - `CORS_ORIGINS=https://<your-vercel-domain>`

### 3. Deploy Frontend (`frontend/`) to Vercel
1. Import the repository in Vercel and set **Root Directory** = `frontend`.
2. Add Environment Variable:
   - `NEXT_PUBLIC_API_URL=https://<your-render-or-railway-backend-domain>`
3. Deploy — Vercel provides HTTPS automatically (required for mobile selfie camera).
4. Copy your live Vercel URL (`https://...vercel.app`) into `FRONTEND_URL` and `CORS_ORIGINS` on Render/Railway and redeploy the backend so CSRF & CORS allow your live frontend.
