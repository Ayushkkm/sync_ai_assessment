"""Replay fixtures/events.jsonl line-by-line against a running service."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings


def _build_feed_token_map() -> dict[str, str]:
    settings = get_settings()
    token_map = settings.load_token_map()
    feed_tokens: dict[str, str] = {}
    for token, meta in token_map.items():
        if meta.role == "feed":
            feed_tokens[meta.identity] = token
    return feed_tokens


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay events.jsonl against POST /events")
    parser.add_argument(
        "--base-url",
        default="http://localhost:8000",
        help="Base URL of the running service",
    )
    parser.add_argument(
        "--fixture",
        default=str(ROOT / "fixtures" / "events.jsonl"),
        help="Path to JSONL fixture file",
    )
    args = parser.parse_args()

    feed_tokens = _build_feed_token_map()
    fixture_path = Path(args.fixture)
    if not fixture_path.exists():
        print(f"Fixture not found: {fixture_path}", file=sys.stderr)
        return 1

    with httpx.Client(base_url=args.base_url, timeout=15.0) as client:
        for line_no, raw_line in enumerate(
            fixture_path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if not raw_line.strip():
                continue
            record = json.loads(raw_line)
            feed = record["feed"]
            event = record["event"]
            token = feed_tokens.get(feed)
            if not token:
                print(f"Line {line_no}: no token configured for feed '{feed}'", file=sys.stderr)
                return 1

            resp = client.post(
                "/events",
                json=event,
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code == 409:
                print(
                    f"[{line_no:02d}] feed={feed} event_id={event['event_id']} -> 409 Conflict (expected on conflict cases)"
                )
                continue
            resp.raise_for_status()
            body = resp.json()
            print(
                f"[{line_no:02d}] feed={feed} event_id={event['event_id']} -> {resp.status_code} {body['status']}"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
