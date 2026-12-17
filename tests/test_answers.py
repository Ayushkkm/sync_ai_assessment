"""Tests for POST /answers visibility, parsing, conflicts, and no-fallback rules."""

from __future__ import annotations

from tests.conftest import auth_header, replay_fixture_file


def test_alder_answers_after_fixture_replay(client, tokens):
    replay_fixture_file(client, tokens)
    q = "  what are the payment terms?  "

    # Alder Ops sees only terms-02 (rev 1, net 30); terms-01 rev 3 is finance-only
    # and must NOT fall back to terms-01 rev 2 or rev 1.
    ops_kite = client.post(
        "/answers",
        json={"supplier": "  kite bearings ", "question": q},
        headers=auth_header(tokens["alder_ops"]),
    )
    assert ops_kite.status_code == 200
    assert ops_kite.json() == {
        "status": "answered",
        "net_days": 30,
        "citations": [
            {
                "document_id": "terms-02",
                "revision": 1,
                "supporting_line": "Payment terms: net 30 days.",
            }
        ],
    }

    # Alder Finance sees both terms-01 rev 3 (net 45) and terms-02 rev 1 (net 30) -> conflict
    fin_kite = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_header(tokens["alder_finance"]),
    )
    assert fin_kite.status_code == 200
    fin_body = fin_kite.json()
    assert fin_body["status"] == "conflicting_evidence"
    assert fin_body["net_days"] is None
    assert len(fin_body["citations"]) == 2

    # Withdrawn Finch Metals -> insufficient_evidence
    ops_finch = client.post(
        "/answers",
        json={"supplier": "Finch Metals", "question": "What are the payment terms?"},
        headers=auth_header(tokens["alder_ops"]),
    )
    assert ops_finch.status_code == 200
    assert ops_finch.json() == {
        "status": "insufficient_evidence",
        "net_days": None,
        "citations": [],
    }

    # Cedar Components has no "Payment terms: net N days." line -> insufficient_evidence
    ops_cedar = client.post(
        "/answers",
        json={"supplier": "Cedar Components", "question": "What are the payment terms?"},
        headers=auth_header(tokens["alder_ops"]),
    )
    assert ops_cedar.status_code == 200
    assert ops_cedar.json() == ops_finch.json()

    # Wren Plastics is finance-only: Finance gets 75, Ops gets identical insufficient_evidence shape
    fin_wren = client.post(
        "/answers",
        json={"supplier": "Wren Plastics", "question": "What are the payment terms?"},
        headers=auth_header(tokens["alder_finance"]),
    )
    assert fin_wren.status_code == 200
    assert fin_wren.json()["status"] == "answered"
    assert fin_wren.json()["net_days"] == 75

    ops_wren = client.post(
        "/answers",
        json={"supplier": "Wren Plastics", "question": "What are the payment terms?"},
        headers=auth_header(tokens["alder_ops"]),
    )
    assert ops_wren.status_code == 200
    assert ops_wren.json() == {
        "status": "insufficient_evidence",
        "net_days": None,
        "citations": [],
    }

    # Absent supplier has the exact same shape & status as inaccessible evidence
    ops_missing = client.post(
        "/answers",
        json={"supplier": "Unknown Supplier Co", "question": "What are the payment terms?"},
        headers=auth_header(tokens["alder_ops"]),
    )
    assert ops_missing.status_code == 200
    assert ops_missing.json() == ops_wren.json()


def test_unsupported_question_returns_4xx(client, tokens):
    resp = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What is the delivery address?"},
        headers=auth_header(tokens["alder_ops"]),
    )
    assert resp.status_code == 400
