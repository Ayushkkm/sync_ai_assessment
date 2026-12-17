"""Concurrency tests using separate real Postgres connections in parallel threads."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg.rows import dict_row

from app.models import EventIn
from app.service import ConflictError, ingest_event


def _ingest_with_new_connection(company_id: str, payload: dict) -> tuple[int, str]:
    """Open an independent Postgres connection and execute ingest_event."""
    db_url = os.environ["DATABASE_URL"]
    event = EventIn.model_validate(payload)
    with psycopg.connect(db_url, row_factory=dict_row) as conn:
        try:
            res = ingest_event(conn, company_id, payload, event)
            return (200, res.status)
        except ConflictError:
            return (409, "conflict")


def test_concurrent_out_of_order_revisions_keep_highest_revision():
    """Send revisions 1..10 concurrently on separate connections; revision 10 must win."""
    revisions = [3, 10, 1, 7, 5, 9, 2, 8, 4, 6]
    payloads = [
        {
            "event_id": f"conc-{rev}",
            "document_id": "doc-concurrent",
            "revision": rev,
            "operation": "upsert",
            "supplier": "Concurrent Corp",
            "visibility": "operations",
            "excerpt": f"Payment terms: net {10 + rev} days.",
        }
        for rev in revisions
    ]

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(
            pool.map(lambda p: _ingest_with_new_connection("alder", p), payloads)
        )

    assert all(code == 200 for code, _ in results), results
    statuses = [status for _, status in results]
    assert "applied" in statuses
    assert all(s in ("applied", "stale") for s in statuses)

    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        doc = conn.execute(
            """
            SELECT latest_revision, excerpt
            FROM documents
            WHERE company_id = 'alder' AND document_id = 'doc-concurrent'
            """
        ).fetchone()
        assert doc is not None
        assert doc["latest_revision"] == 10
        assert doc["excerpt"] == "Payment terms: net 20 days."

        count = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM ingestion_events
            WHERE company_id = 'alder' AND document_id = 'doc-concurrent'
            """
        ).fetchone()
        assert count["cnt"] == 10


def test_concurrent_retries_and_conflicting_revision():
    """Simultaneous retries + conflicting revision on separate Postgres connections."""
    identical = {
        "event_id": "race-evt-1",
        "document_id": "doc-race",
        "revision": 1,
        "operation": "upsert",
        "supplier": "Race Supply",
        "visibility": "operations",
        "excerpt": "Payment terms: net 30 days.",
    }
    conflicting = {
        "event_id": "race-evt-2",
        "document_id": "doc-race",
        "revision": 1,
        "operation": "upsert",
        "supplier": "Race Supply",
        "visibility": "operations",
        "excerpt": "Payment terms: net 45 days.",
    }

    work = [identical, identical, identical, conflicting]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda p: _ingest_with_new_connection("alder", p), work)
        )

    codes_200 = [s for code, s in results if code == 200]
    codes_409 = [s for code, s in results if code == 409]
    assert codes_200.count("applied") == 1
    assert len(codes_200) + len(codes_409) == 4
    # Either `identical` acquired the lock first (1 applied + 2 retries + 1 conflict)
    # or `conflicting` acquired the lock first (1 applied + 3 conflicts).
    assert (len(codes_200) == 3 and codes_200.count("retry") == 2 and len(codes_409) == 1) or (
        len(codes_200) == 1 and len(codes_409) == 3
    )

    # Also verify pure concurrent identical retries always produce 1 applied + 3 retries
    retry_payload = {
        "event_id": "race-retry-only",
        "document_id": "doc-race-retry",
        "revision": 1,
        "operation": "upsert",
        "supplier": "Race Supply",
        "visibility": "operations",
        "excerpt": "Payment terms: net 30 days.",
    }
    with ThreadPoolExecutor(max_workers=4) as pool:
        retry_results = list(
            pool.map(lambda p: _ingest_with_new_connection("alder", p), [retry_payload] * 4)
        )
    retry_statuses = [s for code, s in retry_results if code == 200]
    assert len(retry_statuses) == 4
    assert retry_statuses.count("applied") == 1
    assert retry_statuses.count("retry") == 3
