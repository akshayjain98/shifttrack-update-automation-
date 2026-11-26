"""Shared API dependencies: DB session, authenticated user, CSRF guard."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import CSRF_HEADER, SESSION_COOKIE, decode_session_token
from app.models import User

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:]
    user_id = decode_session_token(token) if token else None
    user = db.get(User, user_id) if user_id else None
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    # CSRF: state-changing requests must carry a custom header, which browsers only send
    # cross-origin after a CORS preflight that our CORS policy restricts to CORS_ORIGINS.
    if request.method not in SAFE_METHODS and request.cookies.get(SESSION_COOKIE) and not request.headers.get(CSRF_HEADER):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing {CSRF_HEADER} header")
    return user
