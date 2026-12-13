# CarbonX Setup Guide (`SETUP.md`)

The main web application lives at the repository root (`src/` → Vite on port `5000`), backed by the Python FastAPI MRV service in `backend/app/` (port `8000`) and optional Node Polygon service in `backend/src/` (port `3001`).

---

## 1. Supabase Configuration

1. Open your Supabase project dashboard (`ihyqhisxgdwxudnxksts` by default; see `AGENTS.md`) → **Settings → API**.
2. Copy **Project URL**, **anon/publishable key**, and **service_role key**.

**Root `.env` (Frontend):**

```env
VITE_SUPABASE_URL=https://ihyqhisxgdwxudnxksts.supabase.co
VITE_SUPABASE_ANON_KEY=<anon-or-publishable-key>
```

**`backend/.env` (Python API):**

```env
SUPABASE_URL=https://ihyqhisxgdwxudnxksts.supabase.co
SUPABASE_SERVICE_ROLE_KEY=<service-role-key>
JWT_SECRET_KEY=<at-least-32-random-characters>
GEE_PROJECT=carbonx-507617
CARBONX_ALLOW_DEV_OTP=1
CARBONX_ACCEPT_SIMULATED_PAYMENTS=1
```

All 10 migrations live under `supabase/` (`01_*` through `10_trust_controls.sql`). OTPs are stored in Redis (`carbonx:otp:<phone>`) with an automatic in-memory fallback when Redis is off.

---

## 2. Python FastAPI Backend (`:8000`)

```powershell
cd backend
pip install -r requirements.txt
# Earth Engine (optional for live Sentinel-2 scans): earthengine authenticate
python -m uvicorn app.main:app --reload --port 8000
```

Seed demo data if needed:

```powershell
python scripts/seed_marketplace_data.py
python scripts/seed_land_registry.py
```

---

## 3. Frontend Web Client (`:5000`)

```powershell
npm install
npm run dev   # http://localhost:5000 (proxies /py-api -> :8000, /bc-api -> :3001)
```

---

## 4. Docker Compose (Local & Production)

- **Production topology** (only port `5000` published; backend/Redis internal on Docker network):

```powershell
.\scripts\devops.ps1 build
.\scripts\devops.ps1 up
```

- **Development overlay** (publishes `:8000` and `:6379` on `127.0.0.1` alongside `:5000`):

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
# Or: .\scripts\devops.ps1 dev
```

---

## 5. Blockchain Service (Optional Roadmap — `:3001`)

```powershell
cd backend
npm install
npm run dev
```

Requires `RPC_URL`, contract addresses, private keys, and `BLOCKCHAIN_API_SECRET` in `backend/.env` for live testnet writes. Live operational settlement in CarbonX uses PostgreSQL + the SHA-256 hash ledger (`ledger_events`).
