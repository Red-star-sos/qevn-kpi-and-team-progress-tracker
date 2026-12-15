# QEVN

QEVN is a full-stack People Operations & Delivery OS built with FastAPI, PostgreSQL 16, Redis, S3-compatible storage (Silo), Next.js 16, and Better Auth.

## Key features

- Google and GitHub OAuth, plus six-digit email OTP delivered through Resend
- Workday attendance timer with break controls and reminders
- Tasks with checklists, reviews, and S3-compatible evidence uploads
- KRA/KPI performance cycles, scoring, and forecasting
- Team collaboration chat with GitHub commit and pull-request analytics
- Ask QEVN Copilot with retrieval-augmented generation (RAG)

## Project structure

- `backend/`: FastAPI API, domain logic, background worker, and tests
- `frontend/`: Next.js application and UI
- `db/`: PostgreSQL schema and migrations
- `docs/`: product and implementation documentation
- `scripts/`: test, backup, restore, and demo utilities
- `docker-compose.yml`: local development services
- `docker-compose.prod.yml`: production overrides
- `Caddyfile`: production reverse proxy and HTTPS configuration

## Quick start

Prerequisites: Docker with Compose, and OpenSSL for generating local development keys.

1. Copy the example environment file and fill in the database password, JWT configuration, and `BETTER_AUTH_SECRET`. OAuth credentials are optional; set `RESEND_API_KEY` to enable email OTP.

   ```powershell
   cp .env.example .env
   ```

   For local development, create the signing key pair mounted by Compose and set `JWT_PUBLIC_KEY` in `.env` to the matching public PEM, with newlines represented as literal `\n`:

   ```powershell
   New-Item -ItemType Directory -Force .local
   openssl genrsa -out .local/dev-jwt-private.pem 2048
   openssl rsa -in .local/dev-jwt-private.pem -pubout -out .local/dev-jwt-public.pem
   ```

   Set `BETTER_AUTH_SECRET` to a random value of at least 32 characters. Keep `.env` and `.local/` private; neither belongs in Git. `JWT_PRIVATE_KEY` is for production deployments.

2. If enabling Google OAuth, register this redirect URI:

   ```text
   http://localhost:3000/api/auth/callback/google
   ```

   For production, also authorize `https://qevn-kpi-and-team-progress-tracker.vercel.app` and register:

   ```text
   https://qevn-kpi-and-team-progress-tracker.vercel.app/api/auth/callback/google
   ```

3. If enabling GitHub OAuth, register this redirect URI:

   ```text
   http://localhost:3000/api/auth/callback/github
   ```

4. Start the stack:

   ```powershell
   docker compose up -d --build
   ```

5. Open [http://localhost:3000](http://localhost:3000). API documentation is at [http://localhost:8000/docs](http://localhost:8000/docs).

## Using QEVN

1. Sign in or create an account.
2. Your workday timer starts automatically; use **Take Break**, **Resume**, and **End Work** as needed.
3. Work through **My Tasks** and submit evidence or checklists for review.
4. Review your assigned outcomes in **My Goals**.
5. Collaborate in **Team Collab** and ask questions in **Ask QEVN**.

## Tests

Run the backend test suite, then type-check and build the frontend:

```powershell
.\scripts\test-backend.ps1 -v
cd frontend && npx tsc --noEmit && npm run build
```

## Vercel services

The root `vercel.json` defines two services:

- `frontend` (Next.js) is public on all paths. This keeps Better Auth routes such as `/api/auth/*` on Next.js.
- `backend` (FastAPI) is internal. The only service binding is frontend → backend via `QEVN_API_URL`; browser requests use the same-origin `/api/backend/*` Next.js proxy.
- `QEVN_FRONTEND_URL` is a normal backend environment variable, not a service binding. FastAPI uses it for JWKS lookup, email links, OAuth redirects, and other frontend URLs. `APP_BASE_URL` remains as a backwards-compatible fallback.

Configure the required application environment variables in Vercel Project Settings:

- `QEVN_FRONTEND_URL=https://qevn-kpi-and-team-progress-tracker.vercel.app`
- `BETTER_AUTH_URL=https://qevn-kpi-and-team-progress-tracker.vercel.app`
- `NEXT_PUBLIC_APP_URL=https://qevn-kpi-and-team-progress-tracker.vercel.app`
- `QEVN_API_URL` is injected by the frontend → backend service binding; do not set it manually.

For Google sign-in, also set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` there as encrypted variables. In Google Cloud Console, authorize the production origin and add this redirect URI:

```text
https://qevn-kpi-and-team-progress-tracker.vercel.app/api/auth/callback/google
```

Do not upload or commit the downloaded Google `client_secret*.json`. Vercel does not deploy the Compose PostgreSQL, Redis, or S3-compatible storage, so configure hosted equivalents separately. The continuous `backend/worker.py` process also needs a separate worker/daemon deployment.
