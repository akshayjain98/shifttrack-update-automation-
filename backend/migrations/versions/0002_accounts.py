"""multiple ShiftTrack accounts

Adds shifttrack_accounts and scopes daily_updates, automation_executions and the per-account
application_settings by account_id. If SHIFTTRACK_USERNAME/PASSWORD are set in .env, they become
the default account and every existing row is moved onto it, so a single-account install keeps
working unchanged. Without them, existing rows keep account_id NULL and are adopted by the first
account created in the dashboard.

Revision ID: 0002_accounts
Revises: 0001_initial
Create Date: 2026-11-27
"""
import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_accounts"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

# Keep in sync with ACCOUNT_KEYS in app/services/settings_service.py
ACCOUNT_KEYS = [
    "automation_enabled", "default_form_values", "tracker_start_window", "tracker_end_window",
    "tracker_min_work_minutes", "tracker_work_days", "tracker_skip_dates", "fallback_update_text",
    "tracker_saturday_weeks", "tracker_day_overrides", "update_pool", "scheduler_state", "tracker_plan",
    "tracker_state", "api_verified",
]


def _fk(table: str) -> None:
    op.add_column(table, sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(f"fk_{table}_account", table, "shifttrack_accounts", ["account_id"], ["id"], ondelete="CASCADE")


def upgrade() -> None:
    op.create_table(
        "shifttrack_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("username", sa.String(255), nullable=False),
        sa.Column("password_enc", sa.LargeBinary(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("uq_shifttrack_accounts_username", "shifttrack_accounts", ["username"], unique=True)
    op.create_index("uq_shifttrack_accounts_default", "shifttrack_accounts", ["is_default"], unique=True,
                    postgresql_where=sa.text("is_default"))

    for t in ("daily_updates", "automation_executions", "application_settings"):
        _fk(t)

    op.drop_index("uq_daily_updates_update_date", table_name="daily_updates")
    op.create_index("uq_daily_updates_account_date", "daily_updates", ["account_id", "update_date"], unique=True,
                    postgresql_nulls_not_distinct=True)
    op.create_index("ix_automation_executions_account_status", "automation_executions",
                    ["account_id", "execution_status"])
    op.drop_index("ix_application_settings_setting_key", table_name="application_settings")
    op.create_index("uq_application_settings_account_key", "application_settings", ["account_id", "setting_key"],
                    unique=True, postgresql_nulls_not_distinct=True)

    _seed_default_account()


def _seed_default_account() -> None:
    try:
        from app.core.config import get_settings
        from app.core.security import encrypt_bytes
    except Exception:  # noqa: BLE001 - app config unavailable (e.g. offline SQL generation)
        return
    cfg = get_settings()
    if not cfg.shifttrack_configured:
        return
    conn = op.get_bind()
    acc_id = uuid.uuid4()
    conn.execute(
        sa.text("INSERT INTO shifttrack_accounts (id, label, username, password_enc, is_active, is_default) "
                "VALUES (:id, :label, :u, :p, true, true)"),
        {"id": acc_id, "label": "Default", "u": cfg.shifttrack_username,
         "p": encrypt_bytes(cfg.shifttrack_password.get_secret_value().encode())},
    )
    conn.execute(sa.text("UPDATE daily_updates SET account_id = :id"), {"id": acc_id})
    conn.execute(sa.text("UPDATE automation_executions SET account_id = :id"), {"id": acc_id})
    conn.execute(
        sa.text("UPDATE application_settings SET account_id = :id WHERE setting_key = ANY(:keys)"),
        {"id": acc_id, "keys": ACCOUNT_KEYS},
    )


def downgrade() -> None:
    op.drop_index("uq_application_settings_account_key", table_name="application_settings")
    op.execute("DELETE FROM application_settings WHERE account_id IS NOT NULL AND account_id <> "
               "(SELECT id FROM shifttrack_accounts WHERE is_default)")
    op.create_index("ix_application_settings_setting_key", "application_settings", ["setting_key"], unique=True)
    op.drop_index("ix_automation_executions_account_status", table_name="automation_executions")
    op.drop_index("uq_daily_updates_account_date", table_name="daily_updates")
    op.execute("DELETE FROM daily_updates WHERE account_id IS NOT NULL AND account_id <> "
               "(SELECT id FROM shifttrack_accounts WHERE is_default)")
    op.create_index("uq_daily_updates_update_date", "daily_updates", ["update_date"], unique=True)
    for t in ("daily_updates", "automation_executions", "application_settings"):
        op.drop_constraint(f"fk_{t}_account", t, type_="foreignkey")
        op.drop_column(t, "account_id")
    op.drop_table("shifttrack_accounts")
