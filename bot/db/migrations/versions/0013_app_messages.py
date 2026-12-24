"""Лента сообщений бота для приложений: таблица app_messages.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-24
"""
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("key", sa.String(32), nullable=False),
        sa.Column("src", sa.String(16), nullable=False),
        sa.Column("ccy", sa.String(16), nullable=False),
        sa.Column("silent", sa.Boolean(), nullable=False),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_app_messages_user", "app_messages", ["user_id", "id"])


def downgrade() -> None:
    op.drop_table("app_messages")
