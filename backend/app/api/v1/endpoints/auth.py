from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import SESSION_COOKIE, create_session_token, dummy_verify, hash_password, verify_password
from app.models import User
from app.schemas.settings import ChangePasswordRequest, LoginRequest, UserOut
from app.utils.helpers import utcnow

router = APIRouter(prefix="/auth", tags=["auth"])

# Simple in-process brute-force protection: 10 failures per IP per 15 minutes.
_FAILS: dict[str, deque[float]] = defaultdict(deque)
_WINDOW, _MAX_FAILS = 900.0, 10


def _throttled(ip: str) -> bool:
    q = _FAILS[ip]
    now = time.monotonic()
    while q and now - q[0] > _WINDOW:
        q.popleft()
    return len(q) >= _MAX_FAILS


@router.post("/login", response_model=UserOut)
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)) -> UserOut:
    ip = request.client.host if request.client else "unknown"
    if _throttled(ip):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts. Try again later.")
    user = db.execute(select(User).where(User.username == body.username)).scalar_one_or_none()
    if user is None:
        dummy_verify()
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        _FAILS[ip].append(time.monotonic())
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")
    _FAILS.pop(ip, None)
    user.last_login_at = utcnow()
    db.commit()
    token, exp = create_session_token(user.id)
    cfg = get_settings()
    response.set_cookie(
        SESSION_COOKIE, token, httponly=True, secure=cfg.cookie_secure, samesite="lax",
        max_age=cfg.session_ttl_minutes * 60, path="/",
    )
    return UserOut(id=str(user.id), username=user.username)


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> UserOut:
    return UserOut(id=str(user.id), username=user.username)


@router.post("/change-password")
def change_password(body: ChangePasswordRequest, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    db.commit()
    return {"ok": True}
