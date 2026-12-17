"""Database pool management and versioned SQL migration runner."""

from __future__ import annotations

from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def create_pool(database_url: str) -> ConnectionPool:
    """Create a psycopg connection pool safe for PgBouncer transaction pooling.

    prepare_threshold=None disables server-side prepared statements, avoiding
    session-state assumptions on Neon's pooled (-pooler) endpoint.
    """
    return ConnectionPool(
        conninfo=database_url,
        min_size=1,
        max_size=10,
        open=True,
        kwargs={
            "row_factory": dict_row,
            "prepare_threshold": None,
        },
    )


def run_migrations(database_url: str, migrations_dir: Path) -> list[str]:
    """Apply pending .sql migration files in sorted filename order.

    Returns the list of newly applied migration filenames.
    """
    sql_files = sorted(migrations_dir.glob("*.sql"))
    applied_now: list[str] = []

    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        with conn.transaction():
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
            already_applied = {row["version"] for row in rows}

        for sql_file in sql_files:
            version = sql_file.name
            if version in already_applied:
                continue
            sql_text = sql_file.read_text(encoding="utf-8")
            with conn.transaction():
                conn.execute(sql_text)
                conn.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)",
                    (version,),
                )
            applied_now.append(version)

    return applied_now
