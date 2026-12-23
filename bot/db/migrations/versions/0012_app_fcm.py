"""Адрес телефона для push: app_devices.fcm_token.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-23
"""
import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_devices", sa.Column("fcm_token", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("app_devices", "fcm_token")
