"""Password hashing, session tokens and at-rest encryption helpers."""
from __future__ import annotations

import base64
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import get_settings

SESSION_COOKIE = "st_session"
CSRF_HEADER = "X-Requested-With"
_hasher = PasswordHasher()
_ALGO = "HS256"


# ----------------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# Constant-ish time dummy verification so unknown usernames are not distinguishable by timing
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")


def dummy_verify() -> None:
    verify_password("not-the-password", _DUMMY_HASH)


# ----------------------------------------------------------------------- key derivation
def _derive(purpose: bytes) -> bytes:
    secret = get_settings().app_secret_key.get_secret_value().encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"shifttrack-automation", info=purpose).derive(secret)


def _jwt_key() -> bytes:
    return _derive(b"jwt-signing")


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(_derive(b"at-rest-encryption")))


# ----------------------------------------------------------------------- sessions
def create_session_token(user_id: uuid.UUID) -> tuple[str, datetime]:
    s = get_settings()
    exp = datetime.now(timezone.utc) + timedelta(minutes=s.session_ttl_minutes)
    payload = {"sub": str(user_id), "exp": exp, "iat": datetime.now(timezone.utc), "typ": "session"}
    return jwt.encode(payload, _jwt_key(), algorithm=_ALGO), exp


def decode_session_token(token: str) -> uuid.UUID | None:
    try:
        payload = jwt.decode(token, _jwt_key(), algorithms=[_ALGO], options={"require": ["exp", "sub"]})
        if payload.get("typ") != "session":
            return None
        return uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, ValueError):
        return None


# ----------------------------------------------------------------------- encryption
def encrypt_bytes(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def decrypt_bytes(token: bytes) -> bytes | None:
    try:
        return _fernet().decrypt(token)
    except InvalidToken:
        return None


def fingerprint(value: str) -> str:
    """Non-reversible short fingerprint (used to detect credential changes without storing them)."""
    return hashlib.sha256(_derive(b"fingerprint") + value.encode()).hexdigest()[:16]
