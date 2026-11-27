"""keep the old built-in default project for the default account

The built-in default project ("Manoj") was removed: every account now picks its own project from
the list synced from ShiftTrack. The default account was the one that relied on the old built-in
value, so it keeps it explicitly unless a project was already saved. Other accounts start empty
and get theirs from a sync (or Test login).

Revision ID: 0003_default_project
Revises: 0002_accounts
Create Date: 2026-11-27
"""
import sqlalchemy as sa
from alembic import op

revision = "0003_default_project"
down_revision = "0002_accounts"
branch_labels = None
depends_on = None

OLD_DEFAULT_PROJECT = "Manoj"


def upgrade() -> None:
    conn = op.get_bind()
    acc = conn.execute(sa.text("SELECT id FROM shifttrack_accounts WHERE is_default")).scalar()
    if acc is None:
        return
    row = conn.execute(
        sa.text("SELECT id, setting_value FROM application_settings "
                "WHERE account_id = :a AND setting_key = 'default_form_values'"), {"a": acc}
    ).first()
    if row is None:
        conn.execute(
            sa.text("INSERT INTO application_settings (id, setting_key, setting_value, account_id) "
                    "VALUES (gen_random_uuid(), 'default_form_values', CAST(:v AS jsonb), :a)"),
            {"v": '{"project": "%s"}' % OLD_DEFAULT_PROJECT, "a": acc},
        )
    elif not (row[1] or {}).get("project"):
        conn.execute(
            sa.text("UPDATE application_settings SET setting_value = "
                    "COALESCE(setting_value, '{}'::jsonb) || jsonb_build_object('project', CAST(:p AS text)) WHERE id = :id"),
            {"p": OLD_DEFAULT_PROJECT, "id": row[0]},
        )


def downgrade() -> None:
    pass  # the stored value is harmless with the old code (it equals the old built-in default)
