"""Bearer-token authentication and role/tenant scoping."""

from __future__ import annotations

import hmac
from fastapi import Depends, Header, HTTPException, status

from app.config import Settings, TokenIdentity, get_settings


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format; expected Bearer token",
        )
    return parts[1].strip()


def get_current_identity(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> TokenIdentity:
    """Resolve bearer token to a server-side TokenIdentity."""
    token = _extract_bearer_token(authorization)
    token_map = settings.load_token_map()
    for known_token, identity in token_map.items():
        if hmac.compare_digest(token, known_token):
            return identity
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials",
    )


def require_feed_identity(
    identity: TokenIdentity = Depends(get_current_identity),
) -> TokenIdentity:
    """Ensure the authenticated caller has a feed ingestion role."""
    if identity.role != "feed":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Feed credentials required for event ingestion",
        )
    return identity


def require_reader_identity(
    identity: TokenIdentity = Depends(get_current_identity),
) -> TokenIdentity:
    """Ensure the authenticated caller has a procurement reader role."""
    if identity.role not in ("operations", "finance"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reader credentials required for answering questions",
        )
    return identity
