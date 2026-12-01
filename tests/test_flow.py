"""Сквозная проверка: апдейты Telegram -> диспетчер -> хендлеры -> БД, без сети."""
import os
from datetime import datetime
from decimal import Decimal

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from bot.db import repo
from bot.db.engine import create_tables, make_engine, make_sessionmaker
from bot.db.models import Base
from bot.app import build_dispatcher
from bot.keyboards import Nav, Settings
from tests.test_notifications import FakeProvider

DB_URL = os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")


class RecordingSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, (SendMessage, EditMessageText)):
            return Message(message_id=1, date=datetime.now(), chat=Chat(id=100, type="private"), text=method.text)
        return True

    async def stream_content(self, *a, **kw):
        yield b""

    async def close(self):
        pass


@pytest.fixture
async def env():
    engine = make_engine(DB_URL)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
    await create_tables(engine)
    sm = make_sessionmaker(engine)
    session = RecordingSession()
    bot = Bot("42:TEST", session=session)
    dp = build_dispatcher(FakeProvider(), sm, frozenset({1}))
    yield dp, bot, session, sm
    await engine.dispose()


USER = User(id=1, is_bot=False, first_name="D", username="d")
CHAT = Chat(id=100, type="private")


def msg(text, user=USER):
    return Update(update_id=1, message=Message(message_id=1, date=datetime.now(), chat=CHAT, from_user=user, text=text))


def cb(data):
    m = Message(message_id=5, date=datetime.now(), chat=CHAT, from_user=USER, text="x")
    return Update(update_id=2, callback_query=CallbackQuery(id="c", from_user=USER, chat_instance="i", message=m, data=data))


async def test_start_registers_user_and_shows_menu(env):
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/start"))
    assert isinstance(session.calls[0], SendMessage)
    async with sm() as s:
        assert (await repo.get_user(s, 1)).chat_id == 100


async def test_stranger_is_ignored(env):
    dp, bot, session, sm = env
    await dp.feed_update(bot, msg("/start", User(id=2, is_bot=False, first_name="X")))
    assert session.calls == []


async def test_rates_command(env):
    dp, bot, session, _ = env
    await dp.feed_update(bot, msg("/rates"))
    assert "USD" in session.calls[0].text


async def test_switch_bank_buttons(env):
    dp, bot, session, _ = env
    await dp.feed_update(bot, cb(Nav(screen="rates", kind="mono").pack()))
    edit = session.calls[-2]
    assert "Монобанк" in edit.text and "PLN" in edit.text
    buttons = [b.text for row in edit.reply_markup.inline_keyboard for b in row]
    assert "✅ Монобанк" in buttons and "Наличный" not in buttons
    await dp.feed_update(bot, cb(Nav(screen="rates", kind="cash").pack()))
    buttons = [b.text for row in session.calls[-2].reply_markup.inline_keyboard for b in row]
    assert "✅ ПриватБанк" in buttons and "✅ Наличный" in buttons


async def test_settings_flow_creates_alert_and_daily(env):
    dp, bot, session, sm = env
    await dp.feed_update(bot, cb(Settings(action="daily_set", value="0900").pack()))
    await dp.feed_update(bot, cb(Settings(action="alert_kind", value="cash").pack()))
    assert "USD" in str(session.calls[-2].reply_markup)
    await dp.feed_update(bot, cb(Settings(action="alert_thr", value="cash|USD|1").pack()))
    assert "Готово" in session.calls[-2].text  # edit, затем answerCallbackQuery
    async with sm() as s:
        user = await repo.get_user(s, 1)
        assert user.daily_time.hour == 9
        (alert,) = await repo.list_alerts(s, 1)
        assert (alert.ccy, alert.threshold_pct, alert.baseline) == ("USD", Decimal("1"), Decimal("42"))
