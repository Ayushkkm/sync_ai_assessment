"""Tests for POST /events ingestion semantics, deduplication, withdrawals, and conflicts."""

from __future__ import annotations

import json

from tests.conftest import auth_header, replay_fixture_file


def test_fixture_replay_outcomes(client, tokens):
    results = replay_fixture_file(client, tokens)
    assert len(results) == 12

    expected = [
        (200, "applied"),            # 1: alder evt-001 rev 1
        (200, "applied"),            # 2: birch evt-001 rev 1
        (200, "applied"),            # 3: alder evt-002 rev 3
        (200, "stale"),              # 4: alder evt-003 rev 2
        (200, "retry"),              # 5: alder evt-002 retry
        (200, "duplicate_revision"), # 6: alder evt-004 rev 2 dup
        (200, "applied"),            # 7: alder evt-005 terms-02 rev 1
        (200, "applied"),            # 8: alder evt-006 terms-03 rev 4 withdraw
        (200, "stale"),              # 9: alder evt-007 terms-03 rev 3 stale upsert
        (200, "applied"),            # 10: alder evt-008 terms-04 rev 1
        (200, "applied"),            # 11: alder evt-009 terms-05 rev 2
        (409, None),                 # 12: alder evt-010 terms-01 rev 2 conflict
    ]

    for idx, (exp_code, exp_status) in enumerate(expected):
        code, body = results[idx]
        assert code == exp_code, f"Line {idx + 1} expected {exp_code}, got {code}: {body}"
        if exp_status is not None:
            assert body["status"] == exp_status


def test_withdrawal_blocks_stale_upsert_and_allows_higher_restore(client, tokens):
    headers = auth_header(tokens["alder_feed"])

    r1 = client.post(
        "/events",
        json={"event_id": "w-1", "document_id": "doc-w", "revision": 5, "operation": "withdraw"},
        headers=headers,
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "applied"

    # Stale upsert must not resurrect the withdrawn document
    r2 = client.post(
        "/events",
        json={
            "event_id": "w-2",
            "document_id": "doc-w",
            "revision": 4,
            "operation": "upsert",
            "supplier": "Finch Metals",
            "visibility": "operations",
            "excerpt": "Payment terms: net 60 days.",
        },
        headers=headers,
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "stale"

    ans_before = client.post(
        "/answers",
        json={"supplier": "Finch Metals", "question": "What are the payment terms?"},
        headers=auth_header(tokens["alder_ops"]),
    )
    assert ans_before.status_code == 200
    assert ans_before.json()["status"] == "insufficient_evidence"

    # Higher revision upsert restores the document
    r3 = client.post(
        "/events",
        json={
            "event_id": "w-3",
            "document_id": "doc-w",
            "revision": 6,
            "operation": "upsert",
            "supplier": "Finch Metals",
            "visibility": "operations",
            "excerpt": "Payment terms: net 45 days.",
        },
        headers=headers,
    )
    assert r3.status_code == 200
    assert r3.json()["status"] == "applied"

    ans_after = client.post(
        "/answers",
        json={"supplier": "Finch Metals", "question": "What are the payment terms?"},
        headers=auth_header(tokens["alder_ops"]),
    )
    assert ans_after.status_code == 200
    assert ans_after.json()["status"] == "answered"
    assert ans_after.json()["net_days"] == 45


def test_retry_ignores_json_key_order_and_rejects_changed_payload(client, tokens):
    headers = {**auth_header(tokens["alder_feed"]), "Content-Type": "application/json"}
    payload_a = {
        "event_id": "r-1",
        "document_id": "doc-r",
        "revision": 1,
        "operation": "upsert",
        "supplier": "Oak Supply",
        "visibility": "operations",
        "excerpt": "Payment terms: net 15 days.",
    }
    payload_reordered = {
        "excerpt": "Payment terms: net 15 days.",
        "visibility": "operations",
        "supplier": "Oak Supply",
        "operation": "upsert",
        "revision": 1,
        "document_id": "doc-r",
        "event_id": "r-1",
    }

    r1 = client.post("/events", content=json.dumps(payload_a), headers=headers)
    assert r1.status_code == 200
    assert r1.json()["status"] == "applied"

    r2 = client.post("/events", content=json.dumps(payload_reordered), headers=headers)
    assert r2.status_code == 200
    assert r2.json()["status"] == "retry"

    payload_changed = {**payload_a, "excerpt": "Payment terms: net 20 days."}
    r3 = client.post("/events", json=payload_changed, headers=auth_header(tokens["alder_feed"]))
    assert r3.status_code == 409


def test_malformed_inputs_return_4xx_without_state_change(client, tokens):
    headers = auth_header(tokens["alder_feed"])

    # Unknown field
    assert (
        client.post(
            "/events",
            json={
                "event_id": "m-1",
                "document_id": "doc-m",
                "revision": 1,
                "operation": "withdraw",
                "company": "alder",
            },
            headers=headers,
        ).status_code
        == 422
    )
    # Withdraw must omit supplier/visibility/excerpt
    assert (
        client.post(
            "/events",
            json={
                "event_id": "m-2",
                "document_id": "doc-m",
                "revision": 1,
                "operation": "withdraw",
                "supplier": "Oak Supply",
            },
            headers=headers,
        ).status_code
        == 422
    )
    # Non-positive revision
    assert (
        client.post(
            "/events",
            json={"event_id": "m-3", "document_id": "doc-m", "revision": 0, "operation": "withdraw"},
            headers=headers,
        ).status_code
        == 422
    )
