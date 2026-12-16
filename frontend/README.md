# FaceFinder AI — Frontend (`frontend/`)

Next.js 15 (TypeScript + Tailwind CSS v4) web interface for FaceFinder AI:

- `/` — User selfie search page (live circular green/red face-alignment guide, upload/camera search, photo preview & blob download, auto full-screen mode)
- `/admin` — Admin page to connect/delete the shared Google Drive folder link, inspect indexed gallery photos, and manage stored selfies
- `src/lib/api.ts` — API client proxying `/api/*` via Next.js rewrites in `next.config.ts`

## Setup

```powershell
cd frontend
npm install
copy .env.local.example .env.local
```

Configure `frontend/.env.local`:

```env
NEXT_PUBLIC_API_URL=http://localhost:8000
BACKEND_INTERNAL_URL=http://127.0.0.1:8000
```

## Run Development Server

HTTPS on desktop and local Wi-Fi LAN (required for mobile browser live camera):

```powershell
npm run dev
```

Plain HTTP (desktop only):

```powershell
npm run dev:http
```

## Typecheck & Production Build

```powershell
npx tsc --noEmit
npm run build
```
