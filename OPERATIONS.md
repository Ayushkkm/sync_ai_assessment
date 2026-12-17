# Operations Note — Synq AI Procurement Pilot

## 1. Checking Readiness
- **Liveness**: `GET /health` returns `200 {"status": "ok"}` when the FastAPI process is up.
- **Readiness**: `GET /ready` acquires a connection from the `psycopg_pool` and runs `SELECT 1` against Postgres, returning `200 {"status": "ready"}` or `503 {"status": "not_ready"}`.
- **Smoke check after deploy**:
  1. `curl -sf https://<host>/ready`
  2. Run a read-only `POST /answers` query with a demo reader token to verify both auth mapping and Postgres read path end-to-end.

## 2. Diagnosing Repeated Errors After a Deploy
- **503 on `/ready` or 500s on `/events` & `/answers`**:
  - Check `DATABASE_URL` (ensure it points to the Neon `-pooler` endpoint with `?sslmode=require` and valid credentials).
  - Verify `scripts/migrate.py` ran against `DIRECT_DATABASE_URL` (`schema_migrations` contains `001_init.sql`).
  - Confirm `prepare_threshold=None` is set in `app/db.py` so PgBouncer transaction pooling does not fail on server-side prepared statements.
- **401 / 403 spikes**:
  - Inspect `AUTH_TOKENS_JSON` formatting in environment config (invalid JSON fails startup; missing/rotated token returns `401`; reader token hitting `/events` returns `403`).
- **409 spikes on `/events`**:
  - Logs emit `event_conflict` with `company`, `event_id`, `document_id`, and `revision` (never payload excerpts). Query `ingestion_events` by `(company_id, event_id)` or `(company_id, document_id, revision)` to see whether the upstream feed mutated a previously sent `event_id` or sent conflicting business fields for the same revision.

## 3. Helping a Customer Verify an Answer
1. Ask the customer for their **company**, **role** (`operations` or `finance`), and **supplier name** (never expose `finance`-only documents to an `operations` user).
2. Run `POST /answers` with a matching-role token:
   - If `status == "answered"`, share `net_days` and the exact `citations` (`document_id`, `revision`, `supporting_line`).
   - If `status == "conflicting_evidence"`, show the conflicting `document_id` and `revision` pairs so procurement can resolve which contract supersedes the other.
   - If `status == "insufficient_evidence"`, check `documents` for `(company_id, supplier_normalized)` to confirm internally whether the latest revision was `withdraw`, lacked a `Payment terms: net N days.` line, or is `finance`-restricted—without disclosing restricted excerpts to `operations`.

## 4. Stopping a Bad Release Without Losing Newly Ingested Records
- Because all schema changes are **additive, backward-compatible SQL migrations** (`migrations/001_init.sql`) and every accepted event is written atomically to `ingestion_events` + `documents` in Postgres:
  1. **Traffic cutover / rollback**: Route traffic back to the previous container image (or scale down the bad revision) immediately.
  2. **Never roll back the database by restoring an old snapshot** if new events were already acknowledged `200`—doing so would drop committed `ingestion_events`.
  3. **Idempotent replay**: Upstream feeds that saw `5xx` during the bad release can safely retry with the same `event_id` once the healthy container is back.

## 5. Known Gaps & Next Priority
- **Known gaps**:
  - Static bearer tokens in `AUTH_TOKENS_JSON` do not support per-token expiry or zero-downtime key rotation without restarting the app.
  - Payment-term extraction matches only the exact single-line format `Payment terms: net N days.`; multi-line clauses or non-net terms (e.g., milestone billing) return `insufficient_evidence`.
  - No rate limiting or request-size cap middleware in front of `POST /events`.
- **Next priority**: Add structured request-ID correlation (`X-Request-ID`) and a `GET /documents/{document_id}/history` admin/audit endpoint for faster customer support triage.

## 6. Key Implementation Decision & Mistake-Catching Test
- **Implementation decision**: Used a **transaction-scoped advisory lock** (`pg_advisory_xact_lock(hashtext(company_id || ':' || document_id))`) combined with `SELECT ... FOR UPDATE` and a partial unique index `uq_ingestion_events_doc_rev` (`WHERE outcome IN ('applied', 'stale')`).
  - *Why*: `SELECT ... FOR UPDATE` alone cannot lock a row that does not exist yet when two concurrent requests race to insert revision 1 and revision 5 of a new `document_id`. `pg_advisory_xact_lock` serializes per-document writes at transaction scope (compatible with Neon PgBouncer transaction pooling) while still allowing `duplicate_revision` events to be recorded in `ingestion_events` for future retry detection.
- **Test that catches a real mistake**: `test_concurrent_out_of_order_revisions_keep_highest_revision` in `tests/test_concurrency.py` launches 10 parallel threads with separate Postgres connections sending revisions `1..10` out of order. Without the transaction-scoped lock, a lower revision could overwrite a higher revision on initial insert; this test directly verifies that `latest_revision == 10` always wins.
