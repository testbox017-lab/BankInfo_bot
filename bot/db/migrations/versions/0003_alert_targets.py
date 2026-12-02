"""alerts: курс покупки или продажи (side) и уведомления «курс выше / ниже X» (mode, target).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# В 0001 уникальный ключ был без имени: Postgres назвал его сам, в SQLite у него имени нет вовсе
NAMING = {"uq": "uq_%(table_name)s_%(column_0_N_name)s"}


def _old_unique_name() -> str:
    return "alerts_user_id_kind_ccy_key" if op.get_bind().dialect.name == "postgresql" else "uq_alerts_user_id_kind_ccy"


def upgrade() -> None:
    with op.batch_alter_table("alerts", naming_convention=NAMING) as batch:
        batch.drop_constraint(_old_unique_name(), type_="unique")
        batch.add_column(sa.Column("side", sa.String(4), server_default="sale", nullable=False))
        batch.add_column(sa.Column("mode", sa.String(5), server_default="pct", nullable=False))
        batch.add_column(sa.Column("target", sa.Numeric(14, 5), nullable=True))
        batch.alter_column("threshold_pct", existing_type=sa.Numeric(6, 2), nullable=True)
        batch.create_unique_constraint("uq_alerts_target", ["user_id", "kind", "ccy", "side", "mode"])


def downgrade() -> None:
    op.execute("DELETE FROM alerts WHERE mode <> 'pct' OR side <> 'sale'")
    with op.batch_alter_table("alerts", naming_convention=NAMING) as batch:
        batch.drop_constraint("uq_alerts_target", type_="unique")
        batch.drop_column("target")
        batch.drop_column("mode")
        batch.drop_column("side")
        batch.alter_column("threshold_pct", existing_type=sa.Numeric(6, 2), nullable=False)
        batch.create_unique_constraint(_old_unique_name(), ["user_id", "kind", "ccy"])
