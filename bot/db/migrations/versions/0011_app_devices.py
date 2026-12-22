"""Телефоны с Android-приложением: таблица app_devices.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-22
"""
import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(32), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("linked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen", sa.DateTime(), nullable=True),
        sa.Column("code_until", sa.DateTime(), nullable=True),
        sa.Column("code_chat", sa.BigInteger(), nullable=True),
        sa.Column("code_msg", sa.BigInteger(), nullable=True),
        sa.UniqueConstraint("user_id", "name", name="uq_app_devices_name"),
    )


def downgrade() -> None:
    op.drop_table("app_devices")
