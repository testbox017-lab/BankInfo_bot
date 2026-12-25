"""Миграции схемы БД (Alembic) при запуске бота."""
import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, inspect
from sqlalchemy.ext.asyncio import AsyncEngine

log = logging.getLogger(__name__)

MIGRATIONS = Path(__file__).parent / "migrations"
# Схема, которую раньше создавал create_all: такую базу помечаем этой ревизией без изменений
BASELINE = "0001"


def _config(connection: Connection) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.attributes["connection"] = connection
    return cfg


def _upgrade(connection: Connection, revision: str) -> None:
    cfg = _config(connection)
    tables = set(inspect(connection).get_table_names())
    if "users" in tables and "alembic_version" not in tables:
        log.info("База создана до миграций, помечаю ревизией %s", BASELINE)
        command.stamp(cfg, BASELINE)
    current = MigrationContext.configure(connection).get_current_revision()
    known = {r.revision for r in ScriptDirectory.from_config(cfg).walk_revisions()}
    if current is not None and current not in known:
        # После отката: схему успела обновить более новая версия бота. Миграции только добавляют (README),
        # поэтому эта версия работает и с новой схемой; без проверки Alembic не дал бы боту запуститься
        log.warning("База новее этой версии бота (ревизия %s), миграции пропускаю", current)
        return
    command.upgrade(cfg, revision)


async def migrate(engine: AsyncEngine, revision: str = "head") -> None:
    async with engine.begin() as conn:
        await conn.run_sync(_upgrade, revision)
