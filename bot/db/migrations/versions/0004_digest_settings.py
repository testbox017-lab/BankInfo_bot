"""users: настройки ежедневной сводки (источники, валюты, только будни).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("digest_sources", sa.String(64), nullable=True))
        batch.add_column(sa.Column("digest_ccys", sa.String(64), nullable=True))
        batch.add_column(sa.Column("digest_weekdays", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("digest_weekdays")
        batch.drop_column("digest_ccys")
        batch.drop_column("digest_sources")
