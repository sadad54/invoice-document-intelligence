import secrets

from fastapi import Header, HTTPException, Query, status

from app.core.config import get_settings


def require_api_key(
    x_api_key: str | None = Header(default=None),
    api_key: str | None = Query(default=None, include_in_schema=False),
) -> None:
    """X-API-Key header (the query param exists only so the browser can open original files in a new tab)."""
    expected = get_settings().api_key
    if not expected:
        return
    supplied = x_api_key or api_key or ""
    if not secrets.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key")
