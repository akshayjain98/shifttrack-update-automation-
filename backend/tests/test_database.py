"""Database integration tests (real PostgreSQL)."""
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.core.database import BrowserBusyError, browser_lock, browser_lock_held, get_engine
from app.models import AutomationExecution, DailyUpdate, ExecutionType
from app.repositories.execution_repository import ExecutionRepository
from app.repositories.settings_repository import SettingsRepository
from app.utils.helpers import local_today


def test_migrations_created_schema():
    tables = set(inspect(get_engine()).get_table_names())
    assert {"daily_updates", "automation_executions", "application_settings", "users", "alembic_version"} <= tables
    idx = {i["name"] for i in inspect(get_engine()).get_indexes("daily_updates")}
    assert "uq_daily_updates_account_date" in idx
    assert "shifttrack_accounts" in tables


def test_unique_update_per_date(db):
    db.add(DailyUpdate(update_date=local_today()))
    db.commit()
    db.add(DailyUpdate(update_date=local_today()))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_execution_survives_update_deletion(db):
    upd = DailyUpdate(update_date=local_today())
    db.add(upd)
    db.flush()
    ex = ExecutionRepository(db).create(ExecutionType.fill, daily_update_id=upd.id)
    db.commit()
    db.delete(upd)
    db.commit()
    db.expire_all()
    assert db.get(AutomationExecution, ex.id).daily_update_id is None


def test_settings_upsert(db):
    repo = SettingsRepository(db)
    repo.set("k", {"a": 1})
    repo.set("k", {"a": 2})
    db.commit()
    assert repo.get("k") == {"a": 2}
    assert db.execute(text("SELECT count(*) FROM application_settings")).scalar() == 1


def test_browser_lock_is_exclusive():
    assert not browser_lock_held()
    with browser_lock():
        assert browser_lock_held()
        with pytest.raises(BrowserBusyError):
            with browser_lock():
                pass
    assert not browser_lock_held()
