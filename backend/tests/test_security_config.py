import logging

import pytest
from pydantic import ValidationError

from app.automation.mapping import DEFAULT_FIELD_MAPPING, parse_mapping
from app.core.config import Settings
from app.core.logging import RedactingFilter
from app.core.security import (
    create_session_token,
    decode_session_token,
    decrypt_bytes,
    encrypt_bytes,
    hash_password,
    verify_password,
)


def test_password_hashing_is_argon2():
    h = hash_password("correct horse battery")
    assert h.startswith("$argon2")
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong", h)


def test_session_tokens_roundtrip_and_reject_tampering():
    import uuid

    uid = uuid.uuid4()
    token, _ = create_session_token(uid)
    assert decode_session_token(token) == uid
    assert decode_session_token(token[:-2] + "xx") is None


def test_encryption_roundtrip():
    blob = encrypt_bytes(b'{"cookies": []}')
    assert b"cookies" not in blob
    assert decrypt_bytes(blob) == b'{"cookies": []}'
    assert decrypt_bytes(b"garbage") is None


def test_production_rejects_placeholder_secret(monkeypatch):
    with pytest.raises(ValidationError):
        Settings(app_env="production", app_secret_key="CHANGE_ME", database_url="postgresql+psycopg://x/y", _env_file=None)
    with pytest.raises(ValidationError):
        Settings(app_env="test", app_secret_key="x" * 40, database_url="postgresql+psycopg://x/y",
                 tracker_start_window="10:00-09:50", _env_file=None)
    with pytest.raises(ValidationError):
        Settings(app_env="test", app_secret_key="x" * 40, database_url="postgresql+psycopg://x/y",
                 ai_enabled=True, _env_file=None)


def test_log_redaction():
    f = RedactingFilter(["s3cr3t-pass"])
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "login with %s", ("s3cr3t-pass",), None)
    f.filter(rec)
    assert "s3cr3t-pass" not in rec.getMessage()


def test_default_mapping_is_valid_and_navigation_stays_on_site():
    m = parse_mapping(DEFAULT_FIELD_MAPPING)
    assert m.content_min_length() == 50 and m.tracker is not None
    assert m.success.response_url_contains == "/work-update/web-tracker-update"
    bad = {**DEFAULT_FIELD_MAPPING, "navigation": [{"action": "goto", "path": "https://evil.example/"}]}
    with pytest.raises(ValidationError):
        parse_mapping(bad)
