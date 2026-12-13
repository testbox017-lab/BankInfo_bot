"""Тихие часы: users.quiet_from / quiet_to (часы по Киеву), alerts.night_at (разовое уведомление
сработало ночью, пришлём утром).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("quiet_from", sa.SmallInteger(), nullable=True))
        batch.add_column(sa.Column("quiet_to", sa.SmallInteger(), nullable=True))
    with op.batch_alter_table("alerts") as batch:
        batch.add_column(sa.Column("night_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("alerts") as batch:
        batch.drop_column("night_at")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("quiet_to")
        batch.drop_column("quiet_from")
