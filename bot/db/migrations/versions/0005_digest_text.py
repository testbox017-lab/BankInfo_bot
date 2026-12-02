"""users: настройки сводки в TEXT вместо VARCHAR(64).

Полный список источников сводки длиннее 64 символов, и PostgreSQL отказывался его сохранять.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-02
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.alter_column("digest_sources", type_=sa.Text(), existing_type=sa.String(64), existing_nullable=True)
        batch.alter_column("digest_ccys", type_=sa.Text(), existing_type=sa.String(64), existing_nullable=True)


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.alter_column("digest_ccys", type_=sa.String(64), existing_type=sa.Text(), existing_nullable=True)
        batch.alter_column("digest_sources", type_=sa.String(64), existing_type=sa.Text(), existing_nullable=True)
