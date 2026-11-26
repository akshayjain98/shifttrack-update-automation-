"""initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-26
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_login_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    op.create_table(
        "application_settings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("setting_key", sa.String(100), nullable=False),
        sa.Column("setting_value", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_application_settings_setting_key", "application_settings", ["setting_key"], unique=True)

    op.create_table(
        "daily_updates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("update_date", sa.Date(), nullable=False),
        sa.Column("yesterday_work", sa.Text(), nullable=False, server_default=""),
        sa.Column("today_plan", sa.Text(), nullable=False, server_default=""),
        sa.Column("blockers", sa.Text(), nullable=False, server_default=""),
        sa.Column("generated_content", sa.Text()),
        sa.Column("final_content", sa.Text()),
        sa.Column("form_values", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("uq_daily_updates_update_date", "daily_updates", ["update_date"], unique=True)
    op.create_index("ix_daily_updates_status", "daily_updates", ["status"])

    op.create_table(
        "automation_executions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "daily_update_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("daily_updates.id", ondelete="SET NULL"),
        ),
        sa.Column("execution_type", sa.String(32), nullable=False),
        sa.Column("execution_status", sa.String(40), nullable=False, server_default="running"),
        sa.Column("trigger", sa.String(32), nullable=False, server_default="manual"),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("error_message", sa.Text()),
        sa.Column("screenshot_path", sa.String(512)),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_automation_executions_update", "automation_executions", ["daily_update_id"])
    op.create_index("ix_automation_executions_started_at", "automation_executions", ["started_at"])
    op.create_index("ix_automation_executions_status", "automation_executions", ["execution_status"])


def downgrade() -> None:
    op.drop_table("automation_executions")
    op.drop_table("daily_updates")
    op.drop_table("application_settings")
    op.drop_table("users")
