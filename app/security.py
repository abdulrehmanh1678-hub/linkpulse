"""API key generation, hashing and the authentication dependency."""

import hashlib
import secrets

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import ApiKey
from app.ratelimit import enforce

KEY_PREFIX = "lp_"

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="Your LinkPulse API key")
bearer = HTTPBearer(auto_error=False, description="Alternatively: Authorization: Bearer <key>")


def generate_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    # Keys carry 256 bits of randomness, so a fast hash is enough (no password stretching needed).
    return hashlib.sha256(key.encode()).hexdigest()


def display_prefix(key: str) -> str:
    return key[: len(KEY_PREFIX) + 6]


def create_api_key(db: Session, name: str, raw_key: str | None = None) -> tuple[ApiKey, str]:
    """Store a new key and return the row plus the raw key (shown once, never stored)."""
    raw = raw_key or generate_api_key()
    row = ApiKey(name=name, prefix=display_prefix(raw), key_hash=hash_api_key(raw))
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, raw


def find_api_key(db: Session, raw_key: str) -> ApiKey | None:
    return db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(raw_key)))


def require_api_key(
    request: Request,
    response: Response,
    header_key: str | None = Depends(api_key_header),
    bearer_creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> ApiKey:
    raw = header_key or (bearer_creds.credentials if bearer_creds else None)
    if not raw:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Missing API key. Send it in the X-API-Key header.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    key = find_api_key(db, raw)
    if key is None or key.revoked:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid or revoked API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    enforce(request.app.state.api_limiter, f"key:{key.id}", response)
    return key
