# DomainsAI MVP

## Risk & Mitigation

### 1) Hostinger API Rate Limits (429)
- HTTP wrapper retries on `429`, `5xx`, and network failures.
- Exponential backoff with jitter: `base * 2^attempt + jitter`.
- Retry count controlled by `HOSTINGER_MAX_RETRIES`.
- Correlation id logged when available from `X-Correlation-ID` or `X-Request-ID`.

### 2) Purchase Success With Timeout Response
- Domain purchase uses idempotency key (`Idempotency-Key`) per order.
- If purchase request times out (`408`, `504`, network), workflow runs reconciliation:
  - Checks whether domain appears in portfolio.
  - If portfolio reconciliation is unavailable or domain is missing, order is set to `requires_manual_action`.
- System never blindly re-purchases without reconciliation.

### 3) DNS Propagation Delays
- DNS verification does not fail fast on missing records.
- Workflow sets `awaiting_dns_propagation` and schedules retries using RQ scheduler.
- Retry window controlled by `DNS_RECHECK_MAX_ATTEMPTS` and `DNS_RECHECK_DELAY_SECONDS`.
- User can manually trigger `/api/orders/<id>/recheck-dns`.

### 4) Payment Mismatches / Fraud
- Payment verification checks:
  - `to` address exactly matches `PLATFORM_BNB_ADDRESS`.
  - transferred amount `>= required_bnb`.
  - confirmations `>= BNB_CONFIRMATIONS`.
- `tx_hash` is unique in `payments` and cannot be reused across orders.

### 5) Concurrency Issues
- Workflow uses Redis lock (`lock:order:<id>`) to avoid concurrent workers for same order.
- Order row is loaded with DB `FOR UPDATE` lock during processing.
- Repeated jobs are safe because workflow steps are idempotent and step state is persisted.

### 6) Sensitive Data
- No wallet private keys are stored.
- All chain verification is read-only via RPC.
- Structured logs sanitize secret keys (`token`, `authorization`, `password`, etc).
- API tokens are provided only via environment variables.

### 7) System Abuse
- Rate limits on auth and critical endpoints.
- Input validation for brand, TLD, mailboxes, budget, period, currency.
- CSRF protection enabled for all state-changing requests.

## Features
- Session auth (register/login/logout) with bcrypt password hashing.
- Order creation and lifecycle tracking.
- BNB payment verification and tx reuse protection.
- Background provisioning workflow with retries/resume.
- Hostinger integration for domain purchase and DNS setup.
- DNS propagation handling with automatic/manual rechecks.
- Report JSON and audit log trail.
- Docker Compose deployment (`web`, `worker`, `redis`, `postgres`).

## Tech Stack
- Python 3.11+
- Flask + Jinja + Flask-Login + Flask-WTF (CSRF)
- SQLAlchemy + Alembic
- PostgreSQL
- Redis + RQ worker
- Web3.py (BNB verification)
- Requests (Hostinger API)

## Project Layout

```text
domainsai/
  pyproject.toml
  README_MVP.md
  .env.example
  Dockerfile
  docker-compose.yml
  alembic.ini
  src/webapp/
  migrations/
  tests/
```

## Environment Variables
Copy `.env.example` to `.env` and set values.

Required for production:
- `SECRET_KEY`
- `DATABASE_URL`
- `REDIS_URL`
- `PLATFORM_BNB_ADDRESS`
- `BNB_RPC_URL`
- `HOSTINGER_API_TOKEN`
- `HOSTINGER_ITEM_ID_MAP`
- `DRY_RUN=false`

Useful controls:
- `HOSTINGER_MAX_RETRIES`
- `HOSTINGER_RETRY_BASE_SECONDS`
- `DNS_RECHECK_MAX_ATTEMPTS`
- `DNS_RECHECK_DELAY_SECONDS`
- `WORKFLOW_LOCK_TTL_SECONDS`
- `MAILBOX_API_SUPPORTED`

## Local Run (without Docker)

1. Create venv and install dependencies:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -e .
   ```
2. Export env vars from `.env`.
3. Run migrations:
   ```bash
   alembic upgrade head
   ```
4. Start web app:
   ```bash
   gunicorn -w 2 -b 0.0.0.0:8000 webapp.wsgi:app
   ```
5. Start worker in another shell:
   ```bash
   python -m webapp.tasks.worker
   ```

## Docker Compose Run (Local or VPS)

1. Copy env file:
   ```bash
   cp .env.example .env
   ```
2. Edit `.env` with production values.
3. Start stack:
   ```bash
   docker compose up --build -d
   ```
4. View logs:
   ```bash
   docker compose logs -f web
   docker compose logs -f worker
   ```

## Database Migrations

Apply migrations:
```bash
alembic upgrade head
```

Create a new migration revision:
```bash
alembic revision -m "your_change"
```

## Create Admin User

Set in `.env`:
- `ADMIN_EMAIL`
- `ADMIN_PASSWORD`

Then run:
```bash
flask --app webapp.wsgi:app create-admin
```

## VPS Deployment Notes
- Provision VPS with Docker + Docker Compose plugin.
- Clone repo and set `.env`.
- Open inbound port `8000` or place behind Nginx/Caddy reverse proxy.
- Run `docker compose up --build -d`.
- Configure HTTPS in reverse proxy.
- For backups, persist `postgres_data` volume.

## DRY_RUN Mode
- `DRY_RUN=true` keeps the system runnable without real Hostinger/BNB calls.
- Use this mode for smoke tests and environment validation.
- For production, set `DRY_RUN=false` and provide real API/RPC config.
