"""users.last_daily_sent: дата последней ежедневной сводки, чтобы досылать пропущенную.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("last_daily_sent", sa.Date(), nullable=True))
    # Сегодняшнюю сводку считаем уже отправленной, иначе после деплоя придёт повторная
    op.execute("UPDATE users SET last_daily_sent = CURRENT_DATE WHERE daily_time IS NOT NULL")


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("last_daily_sent")
