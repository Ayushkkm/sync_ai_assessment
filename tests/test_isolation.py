"""Tests for company/tenant isolation and role-based access control."""

from __future__ import annotations

from tests.conftest import auth_header, replay_fixture_file


def test_company_isolation_between_alder_and_birch(client, tokens):
    replay_fixture_file(client, tokens)

    # Birch sees only Birch's Kite Bearings (net 90 days)
    birch_ops = client.post(
        "/answers",
        json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
        headers=auth_header(tokens["birch_ops"]),
    )
    assert birch_ops.status_code == 200
    assert birch_ops.json() == {
        "status": "answered",
        "net_days": 90,
        "citations": [
            {
                "document_id": "terms-01",
                "revision": 1,
                "supporting_line": "Payment terms: net 90 days.",
            }
        ],
    }

    # Birch cannot see Alder-only suppliers
    birch_wren = client.post(
        "/answers",
        json={"supplier": "Wren Plastics", "question": "What are the payment terms?"},
        headers=auth_header(tokens["birch_finance"]),
    )
    assert birch_wren.status_code == 200
    assert birch_wren.json() == {
        "status": "insufficient_evidence",
        "net_days": None,
        "citations": [],
    }


def test_role_and_auth_enforcement(client, tokens):
    sample_event = {
        "event_id": "iso-1",
        "document_id": "doc-iso",
        "revision": 1,
        "operation": "withdraw",
    }

    # Missing or invalid credentials -> 401
    assert client.post("/events", json=sample_event).status_code == 401
    assert (
        client.post(
            "/events", json=sample_event, headers=auth_header("bad-token")
        ).status_code
        == 401
    )

    # Reader credentials cannot ingest events -> 403
    for reader_identity in ("alder_ops", "alder_finance", "birch_ops", "birch_finance"):
        resp = client.post(
            "/events", json=sample_event, headers=auth_header(tokens[reader_identity])
        )
        assert resp.status_code == 403

    # Feed credentials cannot query answers -> 403
    for feed_identity in ("alder_feed", "birch_feed"):
        resp = client.post(
            "/answers",
            json={"supplier": "Kite Bearings", "question": "What are the payment terms?"},
            headers=auth_header(tokens[feed_identity]),
        )
        assert resp.status_code == 403
