import secrets

from fastapi import Header, HTTPException, status

from app.foundation.config import settings


def require_token(authorization: str | None = Header(default=None)) -> None:
    if not settings.api_token:
        return
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not secrets.compare_digest(supplied, settings.api_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unauthenticated")
