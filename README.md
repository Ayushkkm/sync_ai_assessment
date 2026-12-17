# Synq AI Procurement Pilot

Python (FastAPI + `psycopg` v3) service backed by Postgres (Neon in production, Docker Postgres locally) that ingests out-of-order, duplicate, and withdrawn supplier document events via `POST /events` and answers structured procurement payment-terms questions with citations via `POST /answers`.

## Project Structure

- [migrations/001_init.sql](migrations/001_init.sql) — Versioned SQL schema (`schema_migrations`, `documents`, `ingestion_events`).
- [app/main.py](app/main.py) — FastAPI endpoints (`/health`, `/ready`, `/events`, `/answers`).
- [app/service.py](app/service.py) — Atomic ingestion, idempotency/conflict checks, and evidence-backed Q&A.
- [app/auth.py](app/auth.py) — Bearer token auth deriving `company_id` and `role` server-side.
- [app/db.py](app/db.py) — `psycopg_pool` connection pool and SQL migration runner.
- [scripts/migrate.py](scripts/migrate.py) — Runs pending SQL migrations against `DIRECT_DATABASE_URL`.
- [scripts/replay_fixtures.py](scripts/replay_fixtures.py) — Replays [fixtures/events.jsonl](fixtures/events.jsonl) in order.
- [tests/](tests/) — Unit/integration/concurrency tests against real Postgres.
- [OPERATIONS.md](OPERATIONS.md) — Readiness, diagnostics, rollback, and design decisions.

---

## Local Setup (Clean Checkout)

### Option A: Docker Compose (Recommended)
```bash
cp .env.example .env
docker compose up --build -d
```
Replay the fixture against the running container:
```bash
docker compose exec app python scripts/replay_fixtures.py --base-url http://localhost:8000
```

### Option B: Local Python + Postgres
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Ensure local Postgres is running and DATABASE_URL / DIRECT_DATABASE_URL in .env point to it
python scripts/migrate.py
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Replay fixtures:
```bash
python scripts/replay_fixtures.py --base-url http://localhost:8000
```
Run the full test suite (requires a running Postgres instance):
```bash
pytest -v
```

---

## Neon Postgres Deployment & Connection Design

1. **Direct vs. Pooled Connections**:
   - **Migrations (`DIRECT_DATABASE_URL`)**: Uses Neon's **direct** (non-pooler) connection string so DDL statements in `scripts/migrate.py` run cleanly without pooler timeouts or restrictions.
   - **Application (`DATABASE_URL`)**: Uses Neon's **pooled** (`-pooler`) PgBouncer endpoint in transaction-pooling mode.
   - **No session state**: `app/db.py` sets `prepare_threshold=None` (disabling server-side prepared statements) and `app/service.py` uses only transaction-scoped primitives (`with conn.transaction():`, `pg_advisory_xact_lock`, and `SELECT ... FOR UPDATE`).

2. **Migration Rehearsal (Neon Branch)**:
   ```bash
   # 1. Create a disposable Neon branch (e.g., via Neon CLI or console)
   neon branches create --name migration-rehearsal
   # 2. Run migrations against the branch's direct URL
   DIRECT_DATABASE_URL="postgresql://<user>:<pass>@<branch-direct-host>/neondb?sslmode=require" python scripts/migrate.py
   # 3. Verify schema_migrations and delete the rehearsal branch
   ```

3. **Smoke Check**:
   ```bash
   curl -sf https://<your-deployed-host>/ready
   curl -sf -X POST https://<your-deployed-host>/answers \
     -H "Authorization: Bearer <ALDER_OPS_TOKEN>" \
     -H "Content-Type: application/json" \
     -d '{"supplier":"Kite Bearings","question":"What are the payment terms?"}'
   ```

4. **Secrets Management**:
   - Credentials are never committed to Git, logs, or READMEs.
   - `AUTH_TOKENS_JSON`, `DATABASE_URL`, and `DIRECT_DATABASE_URL` are injected via platform environment secrets (locally via `.env`, which is gitignored).
