"""Догоняющая сводка, заблокировавшие бота и миграции схемы."""
import os
from datetime import datetime, time
from decimal import Decimal

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text

from bot import notifications
from bot.db import repo
from bot.db.engine import make_engine, make_sessionmaker
from bot.db.migrate import migrate
from bot.db.models import Base
from tests.test_notifications import FakeProvider, Outbox, sm  # noqa: F401  (фикстура sm)

DB_URL = os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
DAY = datetime(2026, 12, 1, 0, 0)


def at(h, m, day=DAY):
    return day.replace(hour=h, minute=m)


async def test_missed_digest_is_sent_after_restart(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_user(s, 2, 200, "b")
        await repo.set_daily_time(s, 1, time(9, 0), at(8, 0))
        await repo.set_daily_time(s, 2, time(7, 0), at(6, 0))
    out = Outbox()
    # бот лежал с 06:59 до 10:30: сводку на 09:00 досылаем, на 07:00 уже поздно (больше 3 часов)
    assert await notifications.send_daily(sm, FakeProvider(), out, at(10, 30)) == 1
    assert [chat for chat, _ in out.messages] == [100]
    # на следующий день оба получают вовремя
    tomorrow = datetime(2026, 12, 2)
    assert await notifications.send_daily(sm, FakeProvider(), out, at(7, 0, tomorrow)) == 1
    assert await notifications.send_daily(sm, FakeProvider(), out, at(9, 0, tomorrow)) == 1


async def test_time_already_passed_today_starts_tomorrow(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.set_daily_time(s, 1, time(9, 0), at(9, 30))
    out = Outbox()
    assert await notifications.send_daily(sm, FakeProvider(), out, at(9, 31)) == 0
    assert await notifications.send_daily(sm, FakeProvider(), out, at(9, 0, datetime(2026, 12, 2))) == 1


async def test_blocked_user_gets_notifications_turned_off(sm):  # noqa: F811
    async with sm() as s:
        await repo.upsert_user(s, 1, 100, "a")
        await repo.upsert_user(s, 2, 200, "b")
        for uid in (1, 2):
            await repo.set_daily_time(s, uid, time(9, 0), at(8, 0))
        await repo.upsert_alert(s, 1, "cash", "USD", Decimal("1"), Decimal("40"))

    sent = []

    async def send(chat_id, text_):
        if chat_id == 100:
            raise TelegramForbiddenError(method=SendMessage(chat_id=chat_id, text=text_), message="bot was blocked by the user")
        sent.append(chat_id)

    assert await notifications.send_daily(sm, FakeProvider(), send, at(9, 0)) == 2
    assert sent == [200]
    async with sm() as s:
        assert (await repo.get_user(s, 1)).daily_time is None
        assert await repo.list_alerts(s, 1) == []
        assert (await repo.get_user(s, 2)).daily_time == time(9, 0)


@pytest.fixture
async def engine():
    eng = make_engine(DB_URL)
    async with eng.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
        await c.execute(text("DROP TABLE IF EXISTS alembic_version"))
    yield eng
    async with eng.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
        await c.execute(text("DROP TABLE IF EXISTS alembic_version"))
    await eng.dispose()


def _diff(conn):
    return compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)


async def test_migrations_build_schema_matching_models(engine):
    await migrate(engine)
    async with engine.connect() as c:
        assert await c.run_sync(_diff) == []
        assert (await c.execute(text("SELECT version_num FROM alembic_version"))).scalar() == "0002"
    await migrate(engine)  # повторный запуск ничего не ломает


async def test_legacy_database_is_stamped_and_upgraded(engine):
    # база как на сервере до миграций: схема 0001, таблицы alembic_version нет
    await migrate(engine, "0001")
    async with engine.begin() as c:
        await c.execute(text("DROP TABLE alembic_version"))
        await c.execute(text("INSERT INTO users (id, chat_id, daily_time) VALUES (1, 100, '09:00:00'), (2, 200, NULL)"))
    await migrate(engine)
    async with engine.connect() as c:
        cols = await c.run_sync(lambda sc: {col["name"] for col in inspect(sc).get_columns("users")})
        assert "last_daily_sent" in cols
        rows = dict((await c.execute(text("SELECT id, last_daily_sent FROM users"))).all())
    assert rows[1] is not None and rows[2] is None  # сегодняшнюю сводку после деплоя не дублируем
    sm_ = make_sessionmaker(engine)
    async with sm_() as s:
        assert (await repo.get_user(s, 1)).last_daily_sent is not None
