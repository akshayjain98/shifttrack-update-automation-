"""Test configuration.

* Uses a dedicated PostgreSQL database (<POSTGRES_DB>_test, or TEST_DATABASE_URL), created and
  migrated with Alembic once per session and truncated before every test.
* Points SHIFTTRACK_URL at the local mock server - tests NEVER talk to the real ShiftTrack.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from tests.mock_shifttrack.server import start_server

# ---------------------------------------------------------------- environment (before importing app)
_mock_server, MOCK_STATE = start_server()
MOCK_URL = f"http://127.0.0.1:{_mock_server.server_address[1]}/"

_base_db = os.environ.get("DATABASE_URL", "postgresql+psycopg://shifttrack_user:password@localhost:5432/shifttrack")
TEST_DB_URL = os.environ.get("TEST_DATABASE_URL") or _base_db.rsplit("/", 1)[0] + "/" + _base_db.rsplit("/", 1)[1].split("?")[0] + "_test"
_DATA_DIR = Path(tempfile.mkdtemp(prefix="st-test-"))

os.environ.update(
    {
        "APP_ENV": "test",
        "APP_SECRET_KEY": "test-secret-key-that-is-long-enough-1234567890",
        "DATABASE_URL": TEST_DB_URL,
        "DATA_DIR": str(_DATA_DIR),
        "ADMIN_USERNAME": "admin",
        "ADMIN_PASSWORD": "test-admin-password",
        "SHIFTTRACK_URL": MOCK_URL,
        "SHIFTTRACK_USERNAME": MOCK_STATE.user,
        "SHIFTTRACK_PASSWORD": MOCK_STATE.password,
        "SHIFTTRACK_MODE": "browser",  # API-mode tests opt in with an api_cfg (see test_automation_api.py)
        "BROWSER_HEADLESS": "true",
        "BROWSER_TIMEOUT": "8000",
        "AUTO_SUBMIT": "false",
        "AI_ENABLED": "false",
        "CORS_ORIGINS": "http://localhost:3000",
        "LOG_LEVEL": "WARNING",
    }
)


def _ensure_database() -> None:
    import psycopg

    url = TEST_DB_URL.replace("postgresql+psycopg://", "postgresql://")
    base, name = url.rsplit("/", 1)
    with psycopg.connect(base + "/postgres", autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{name}"')


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    from alembic import command
    from alembic.config import Config

    _ensure_database()
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    command.downgrade(cfg, "base") if _has_tables() else None
    command.upgrade(cfg, "head")


def _has_tables() -> bool:
    from sqlalchemy import inspect

    from app.core.database import get_engine

    return bool(inspect(get_engine()).get_table_names())


@pytest.fixture(autouse=True)
def _clean(_database) -> None:  # noqa: ANN001
    from sqlalchemy import text

    from app.core.database import get_engine

    with get_engine().begin() as conn:
        conn.execute(text("TRUNCATE automation_executions, daily_updates, application_settings, users, "
                          "shifttrack_accounts RESTART IDENTITY CASCADE"))
    MOCK_STATE.reset()
    from app.core.config import get_settings
    from app.main import seed_default_account

    for p in get_settings().browser_dir.glob("*"):
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    seed_default_account()  # the mock ShiftTrack user from .env becomes the default account


@pytest.fixture
def db():  # noqa: ANN201
    from app.core.database import session_factory

    s = session_factory()()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def client():  # noqa: ANN201
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def auth_client(client):  # noqa: ANN001, ANN201
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-admin-password"})
    assert r.status_code == 200, r.text
    client.headers.update({"X-Requested-With": "XMLHttpRequest"})
    return client


@pytest.fixture
def mock_state():  # noqa: ANN201
    return MOCK_STATE


@pytest.fixture
def verified_mapping(db):  # noqa: ANN001, ANN201
    from app.services.settings_service import SettingsService

    s = SettingsService(db)
    s.update({"field_mapping_verified": True})
    db.commit()
    return s
