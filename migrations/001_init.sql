-- 001_init.sql: Initial schema for Synq AI procurement pilot
-- Tracks applied migrations, immutable ingestion event log, and current document state.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Current state of each document per company (including withdrawn tombstones).
CREATE TABLE IF NOT EXISTS documents (
    company_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    latest_revision INTEGER NOT NULL CHECK (latest_revision > 0),
    operation TEXT NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    supplier TEXT,
    supplier_normalized TEXT,
    visibility TEXT CHECK (visibility IS NULL OR visibility IN ('operations', 'finance')),
    excerpt TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (company_id, document_id)
);

-- Fast lookup for POST /answers by company and normalized supplier name.
CREATE INDEX IF NOT EXISTS idx_documents_company_supplier
    ON documents (company_id, supplier_normalized)
    WHERE operation = 'upsert';

-- Append-only event log for idempotency, stale tracking, and conflict detection.
CREATE TABLE IF NOT EXISTS ingestion_events (
    id BIGSERIAL PRIMARY KEY,
    company_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    operation TEXT NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    supplier TEXT,
    visibility TEXT CHECK (visibility IS NULL OR visibility IN ('operations', 'finance')),
    excerpt TEXT,
    payload_hash TEXT NOT NULL,
    business_hash TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('applied', 'stale', 'duplicate_revision')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_ingestion_events_company_event UNIQUE (company_id, event_id)
);

-- Enforce one canonical business payload per (company_id, document_id, revision)
-- across applied and stale records; duplicate_revision rows reference the same revision
-- with an identical business_hash.
CREATE UNIQUE INDEX IF NOT EXISTS uq_ingestion_events_doc_rev
    ON ingestion_events (company_id, document_id, revision)
    WHERE outcome IN ('applied', 'stale');
