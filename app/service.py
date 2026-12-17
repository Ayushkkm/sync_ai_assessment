"""Core business logic for atomic event ingestion and evidence-backed Q&A."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import psycopg

from app.models import AnswerOut, AnswerRequest, Citation, EventIn, EventOut

SUPPORTED_QUESTION = "what are the payment terms?"
PAYMENT_TERMS_LINE_RE = re.compile(r"^Payment terms: net ([1-9][0-9]*) days\.$")


class ConflictError(Exception):
    """Raised when an event_id or (document_id, revision) conflicts with existing data."""


class UnsupportedQuestionError(Exception):
    """Raised when a question is outside the supported structured contract."""


def canonical_json_hash(payload: dict[str, Any]) -> str:
    """Hash a JSON object deterministically regardless of key order."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def business_fields_hash(event: EventIn) -> str:
    """Hash only the business fields used for duplicate_revision / conflict checks."""
    fields = {
        "operation": event.operation,
        "supplier": event.supplier,
        "visibility": event.visibility,
        "excerpt": event.excerpt,
    }
    return canonical_json_hash(fields)


def extract_payment_term_lines(excerpt: str) -> list[tuple[str, int]]:
    """Return all (exact_line, net_days) matches from an excerpt."""
    matches: list[tuple[str, int]] = []
    for raw_line in excerpt.splitlines():
        match = PAYMENT_TERMS_LINE_RE.match(raw_line)
        if match:
            matches.append((raw_line, int(match.group(1))))
    return matches


def ingest_event(
    conn: psycopg.Connection,
    company_id: str,
    raw_payload: dict[str, Any],
    event: EventIn,
) -> EventOut:
    """Atomically record an ingestion event and update current document state if newest."""
    p_hash = canonical_json_hash(raw_payload)
    b_hash = business_fields_hash(event)
    lock_key = f"{company_id}:{event.document_id}"

    with conn.transaction():
        # Transaction-scoped advisory lock serializes concurrent updates to the same
        # (company_id, document_id), including first-time inserts, without session state.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (lock_key,))

        # 1. Check event_id idempotency / payload conflict.
        existing_event = conn.execute(
            """
            SELECT payload_hash
            FROM ingestion_events
            WHERE company_id = %s AND event_id = %s
            """,
            (company_id, event.event_id),
        ).fetchone()

        if existing_event is not None:
            if existing_event["payload_hash"] == p_hash:
                return EventOut(
                    status="retry",
                    event_id=event.event_id,
                    document_id=event.document_id,
                    revision=event.revision,
                )
            raise ConflictError("event_id already recorded with different payload")

        # 2. Check (company_id, document_id, revision) deduplication / business conflict.
        existing_rev = conn.execute(
            """
            SELECT business_hash
            FROM ingestion_events
            WHERE company_id = %s
              AND document_id = %s
              AND revision = %s
              AND outcome IN ('applied', 'stale')
            """,
            (company_id, event.document_id, event.revision),
        ).fetchone()

        if existing_rev is not None:
            if existing_rev["business_hash"] == b_hash:
                conn.execute(
                    """
                    INSERT INTO ingestion_events (
                        company_id, event_id, document_id, revision,
                        operation, supplier, visibility, excerpt,
                        payload_hash, business_hash, outcome
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'duplicate_revision')
                    """,
                    (
                        company_id,
                        event.event_id,
                        event.document_id,
                        event.revision,
                        event.operation,
                        event.supplier,
                        event.visibility,
                        event.excerpt,
                        p_hash,
                        b_hash,
                    ),
                )
                return EventOut(
                    status="duplicate_revision",
                    event_id=event.event_id,
                    document_id=event.document_id,
                    revision=event.revision,
                )
            raise ConflictError(
                "document revision already recorded with different business fields"
            )

        # 3. Compare against current latest revision of this document.
        current_doc = conn.execute(
            """
            SELECT latest_revision
            FROM documents
            WHERE company_id = %s AND document_id = %s
            FOR UPDATE
            """,
            (company_id, event.document_id),
        ).fetchone()

        if current_doc is None or event.revision > current_doc["latest_revision"]:
            supplier_norm = (
                event.supplier.strip().lower()
                if event.operation == "upsert" and event.supplier is not None
                else None
            )
            conn.execute(
                """
                INSERT INTO documents (
                    company_id, document_id, latest_revision, operation,
                    supplier, supplier_normalized, visibility, excerpt, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (company_id, document_id) DO UPDATE SET
                    latest_revision = EXCLUDED.latest_revision,
                    operation = EXCLUDED.operation,
                    supplier = EXCLUDED.supplier,
                    supplier_normalized = EXCLUDED.supplier_normalized,
                    visibility = EXCLUDED.visibility,
                    excerpt = EXCLUDED.excerpt,
                    updated_at = NOW()
                """,
                (
                    company_id,
                    event.document_id,
                    event.revision,
                    event.operation,
                    event.supplier if event.operation == "upsert" else None,
                    supplier_norm,
                    event.visibility if event.operation == "upsert" else None,
                    event.excerpt if event.operation == "upsert" else None,
                ),
            )
            outcome = "applied"
        else:
            outcome = "stale"

        conn.execute(
            """
            INSERT INTO ingestion_events (
                company_id, event_id, document_id, revision,
                operation, supplier, visibility, excerpt,
                payload_hash, business_hash, outcome
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                company_id,
                event.event_id,
                event.document_id,
                event.revision,
                event.operation,
                event.supplier,
                event.visibility,
                event.excerpt,
                p_hash,
                b_hash,
                outcome,
            ),
        )

        return EventOut(
            status=outcome,
            event_id=event.event_id,
            document_id=event.document_id,
            revision=event.revision,
        )


def answer_question(
    conn: psycopg.Connection,
    company_id: str,
    role: str,
    req: AnswerRequest,
) -> AnswerOut:
    """Answer the supported procurement payment-terms question using visible latest revisions."""
    if req.question.strip().lower() != SUPPORTED_QUESTION:
        raise UnsupportedQuestionError(
            "Unsupported question; expected 'What are the payment terms?'"
        )

    supplier_norm = req.supplier.strip().lower()
    allowed_visibilities = (
        ("operations", "finance") if role == "finance" else ("operations",)
    )

    rows = conn.execute(
        """
        SELECT document_id, latest_revision, excerpt
        FROM documents
        WHERE company_id = %s
          AND supplier_normalized = %s
          AND operation = 'upsert'
          AND visibility = ANY(%s)
        ORDER BY document_id ASC
        """,
        (company_id, supplier_norm, list(allowed_visibilities)),
    ).fetchall()

    citations: list[Citation] = []
    observed_days: set[int] = set()

    for row in rows:
        excerpt = row["excerpt"] or ""
        for supporting_line, net_days in extract_payment_term_lines(excerpt):
            observed_days.add(net_days)
            citations.append(
                Citation(
                    document_id=row["document_id"],
                    revision=row["latest_revision"],
                    supporting_line=supporting_line,
                )
            )

    if not citations:
        return AnswerOut(status="insufficient_evidence", net_days=None, citations=[])

    if len(observed_days) == 1:
        return AnswerOut(
            status="answered",
            net_days=next(iter(observed_days)),
            citations=citations,
        )

    return AnswerOut(
        status="conflicting_evidence",
        net_days=None,
        citations=citations,
    )
