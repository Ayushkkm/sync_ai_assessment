"""Run versioned SQL migrations against DIRECT_DATABASE_URL."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.db import run_migrations


def main() -> None:
    settings = get_settings()
    applied = run_migrations(
        settings.effective_direct_database_url,
        ROOT / "migrations",
    )
    if applied:
        print(f"Applied migrations: {', '.join(applied)}")
    else:
        print("No pending migrations.")


if __name__ == "__main__":
    main()
