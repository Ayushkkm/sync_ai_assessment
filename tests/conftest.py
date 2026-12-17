"""Shared pytest fixtures backed by real Postgres."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_TOKENS = {
    "test-alder-feed": {"identity": "alder_feed", "company_id": "alder", "role": "feed"},
    "test-birch-feed": {"identity": "birch_feed", "company_id": "birch", "role": "feed"},
    "test-alder-ops": {"identity": "alder_ops", "company_id": "alder", "role": "operations"},
    "test-alder-finance": {"identity": "alder_finance", "company_id": "alder", "role": "finance"},
    "test-birch-ops": {"identity": "birch_ops", "company_id": "birch", "role": "operations"},
    "test-birch-finance": {"identity": "birch_finance", "company_id": "birch", "role": "finance"},
}

from app.config import Settings, get_settings  # noqa: E402
from app.db import run_migrations  # noqa: E402
from app.main import app  # noqa: E402

if "TEST_DATABASE_URL" in os.environ:
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
    os.environ["DIRECT_DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
else:
    try:
        _env_settings = Settings()
        os.environ["DATABASE_URL"] = _env_settings.database_url
        os.environ["DIRECT_DATABASE_URL"] = _env_settings.effective_direct_database_url
    except Exception:
        os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/synq_pilot")
        os.environ.setdefault("DIRECT_DATABASE_URL", os.environ["DATABASE_URL"])

os.environ.setdefault("AUTH_TOKENS_JSON", json.dumps(DEFAULT_TOKENS))
get_settings.cache_clear()


@pytest.fixture(scope="session", autouse=True)
def apply_test_migrations() -> None:
    """Ensure schema migrations are applied to the test database."""
    db_url = os.environ["DIRECT_DATABASE_URL"]
    run_migrations(db_url, ROOT / "migrations")


@pytest.fixture(autouse=True)
def clean_database() -> None:
    """Reset all tables between tests for deterministic isolation."""
    db_url = os.environ["DATABASE_URL"]
    with psycopg.connect(db_url) as conn:
        with conn.transaction():
            conn.execute("TRUNCATE TABLE ingestion_events, documents RESTART IDENTITY")


@pytest.fixture()
def client() -> TestClient:
    """FastAPI TestClient with lifespan (connection pool) enabled."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def tokens() -> dict[str, str]:
    """Map identity name -> bearer token for tests."""
    token_map = get_settings().load_token_map()
    return {meta.identity: token for token, meta in token_map.items()}


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def replay_fixture_file(client: TestClient, tokens: dict[str, str]) -> list[tuple[int, dict]]:
    """Replay fixtures/events.jsonl through POST /events and return (status_code, json) per line."""
    fixture_path = ROOT / "fixtures" / "events.jsonl"
    results: list[tuple[int, dict]] = []
    for line in fixture_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        resp = client.post(
            "/events",
            json=item["event"],
            headers=auth_header(tokens[item["feed"]]),
        )
        results.append((resp.status_code, resp.json()))
    return results
