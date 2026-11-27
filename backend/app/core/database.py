"""SQLAlchemy engine/session and a cross-process browser lock based on PostgreSQL advisory locks."""
from __future__ import annotations

import contextlib
from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        _engine = create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=5, max_overflow=5)
        _SessionLocal = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
    return _engine


def session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _SessionLocal is not None
    return _SessionLocal


def get_db() -> Iterator[Session]:
    db = session_factory()()
    try:
        yield db
    finally:
        db.close()


@contextlib.contextmanager
def db_session() -> Iterator[Session]:
    db = session_factory()()
    try:
        yield db
    finally:
        db.close()


# A fixed 64-bit key identifying "the ShiftTrack browser session for this account".
BROWSER_LOCK_KEY = 0x5348_4946_5454_524B  # "SHIFTTRK"


class BrowserBusyError(RuntimeError):
    pass


@contextlib.contextmanager
def browser_lock() -> Iterator[None]:
    """Hold a PostgreSQL session-level advisory lock for the duration of a browser job.

    Works across the API and the scheduler processes, so two browser sessions for the same
    ShiftTrack account can never run concurrently. The lock is released automatically if the
    process dies (the connection closes).
    """
    conn = get_engine().connect()
    try:
        got = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": BROWSER_LOCK_KEY}).scalar()
        if not got:
            raise BrowserBusyError("Another ShiftTrack browser session is already running")
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": BROWSER_LOCK_KEY})
            conn.commit()
    finally:
        conn.close()


def browser_lock_held() -> bool:
    with get_engine().connect() as conn:
        return bool(
            conn.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' AND granted "
                    "AND ((classid::bigint << 32) | objid::bigint) = :k)"
                ),
                {"k": BROWSER_LOCK_KEY},
            ).scalar()
        )


# Two-key advisory locks: (ACCOUNT_LOCK_CLASS, hashtext(account id)) - one job per ShiftTrack account,
# different accounts run in parallel (API mode). Browser mode keeps the single global lock above.
ACCOUNT_LOCK_CLASS = 0x53544143  # "STAC"


@contextlib.contextmanager
def account_lock(account_id: object) -> Iterator[None]:
    conn = get_engine().connect()
    try:
        got = conn.execute(
            text("SELECT pg_try_advisory_lock(:c, hashtext(:a))"), {"c": ACCOUNT_LOCK_CLASS, "a": str(account_id)}
        ).scalar()
        if not got:
            raise BrowserBusyError("Another ShiftTrack job is already running for this account")
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:c, hashtext(:a))"),
                         {"c": ACCOUNT_LOCK_CLASS, "a": str(account_id)})
            conn.commit()
    finally:
        conn.close()


def account_lock_held(account_id: object) -> bool:
    with get_engine().connect() as conn:
        return bool(
            conn.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' AND granted AND objsubid = 2 "
                    "AND classid::bigint = :c AND objid::int = hashtext(:a))"
                ),
                {"c": ACCOUNT_LOCK_CLASS, "a": str(account_id)},
            ).scalar()
        )
