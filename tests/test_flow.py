"""Сквозная проверка: апдейты Telegram -> диспетчер -> хендлеры -> БД, без сети."""
import os
from datetime import datetime
from decimal import Decimal

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageMedia, EditMessageText, SendMessage, SendPhoto
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from bot.app import build_dispatcher
from bot.db import repo
from bot.db.engine import create_tables, make_engine, make_sessionmaker
from bot.db.models import Base
from bot.keyboards import Nav, Settings
from tests.test_notifications import FakeProvider

DB_URL = os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")


class RecordingSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, (SendMessage, EditMessageText, SendPhoto, EditMessageMedia)):
            return Message(message_id=1, date=datetime.now(), chat=Chat(id=100, type="private"), text=getattr(method, "text", None))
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


STRANGER = User(id=2, is_bot=False, first_name="Олег", username="oleg")


def cb_from(data, user):
    m = Message(message_id=5, date=datetime.now(), chat=Chat(id=user.id, type="private"), from_user=user, text="x")
    return Update(update_id=3, callback_query=CallbackQuery(id="c", from_user=user, chat_instance="i", message=m, data=data))


async def test_stranger_requests_access_and_admin_approves(env):
    from bot.access import Access
    dp, bot, session, sm = env

    # чужой не видит курсов, ему предлагают запросить доступ
    await dp.feed_update(bot, msg("/rates", STRANGER))
    assert "запросите доступ" in session.calls[-1].text
    assert "Запросить доступ" in str(session.calls[-1].reply_markup)

    await dp.feed_update(bot, cb_from(Access(action="request").pack(), STRANGER))
    admin_note = session.calls[-1]
    assert admin_note.chat_id == 1 and "Олег (@oleg)" in admin_note.text and "<code>2</code>" in admin_note.text
    await dp.feed_update(bot, cb_from(Access(action="request").pack(), STRANGER))
    assert "уже отправлен" in session.calls[-1].text  # повторный запрос не спамит админа

    # чужой не может одобрить сам себя
    calls_before = len(session.calls)
    await dp.feed_update(bot, cb_from(Access(action="approve", user_id=2).pack(), STRANGER))
    # только ответ на нажатие (чтобы кнопка не «крутилась»), никаких сообщений и одобрения
    assert [type(c).__name__ for c in session.calls[calls_before:]] == ["AnswerCallbackQuery"]
    assert "уже отправлен" in session.calls[-1].text
    async with sm() as s:
        assert (await repo.get_access(s, 2)).status == "pending"

    await dp.feed_update(bot, cb(Access(action="approve", user_id=2).pack()))
    assert session.calls[-1].chat_id == 2 and "открыт" in session.calls[-1].text
    await dp.feed_update(bot, msg("/rates", STRANGER))
    assert "ПриватБанк" in session.calls[-1].text

    # админ видит его в списке и может закрыть доступ
    await dp.feed_update(bot, msg("/users"))
    assert "Олег" in str(session.calls[-1].reply_markup)
    await dp.feed_update(bot, cb(Access(action="revoke", user_id=2).pack()))
    await dp.feed_update(bot, msg("/rates", STRANGER))
    assert session.calls[-1].text == "Доступ к боту закрыт."
    async with sm() as s:
        assert await repo.get_user(s, 2) is None  # рассылки ему больше не уходят


async def test_non_admin_cannot_list_users(env):
    dp, bot, session, sm = env
    from bot.access import AccessControl
    from bot.app import build_dispatcher
    from tests.test_notifications import FakeProvider
    dp2 = build_dispatcher(FakeProvider(), sm, AccessControl(frozenset({1, 3}), frozenset({3})))
    await dp2.feed_update(bot, msg("/users"))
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
    await dp.feed_update(bot, cb(Settings(action="alert_thr", value="cash|USD|sale|p1").pack()))
    assert "Готово" in session.calls[-2].text  # edit, затем answerCallbackQuery
    async with sm() as s:
        user = await repo.get_user(s, 1)
        assert user.daily_time.hour == 9
        (alert,) = await repo.list_alerts(s, 1)
        assert (alert.ccy, alert.threshold_pct, alert.baseline) == ("USD", Decimal("1"), Decimal("42"))


async def test_converter_buttons_and_typed_amount(env):
    from bot.keyboards import Conv
    dp, bot, session, _ = env
    # 1000 грн -> USD по курсу продажи Привата (нал) 42.00
    await dp.feed_update(bot, cb(Conv(src="cash", ccy="USD", dir="buy", amount="1000").pack()))
    assert "1 000.00 UAH = 23.81 USD" in session.calls[-2].text
    assert "продажи 42.00" in session.calls[-2].text
    # меняем направление и пишем сумму сообщением: 100 USD -> UAH по покупке 41.00
    await dp.feed_update(bot, cb(Conv(src="cash", ccy="USD", dir="sell").pack()))
    await dp.feed_update(bot, msg("1 00,5"))
    assert "100.50 USD = 4 120.50 UAH" in session.calls[-1].text
    await dp.feed_update(bot, msg("сто"))
    assert "Не понял сумму" in session.calls[-1].text
    # у НБУ один курс; валюта, которой нет у источника, заменяется на USD
    await dp.feed_update(bot, cb(Conv(src="nbu", ccy="EUR", dir="buy", amount="417").pack()))
    assert "417.00 UAH = 10.00 USD" in session.calls[-2].text and "по курсу 41.70" in session.calls[-2].text
    # команды в режиме конвертера по-прежнему работают; /rates открывает последний выбранный банк (НБУ)
    await dp.feed_update(bot, msg("/rates"))
    assert "Курсы: НБУ" in session.calls[-1].text


async def test_chart_nbu_sends_photo_and_bank_explains_missing_history(env):
    from bot.keyboards import Chart
    dp, bot, session, sm = env
    await dp.feed_update(bot, cb(Chart(src="nbu", ccy="USD", days=30, act="new").pack()))
    # картинка рисуется заново: сначала отвечаем на нажатие, чтобы Telegram не ждал, потом шлём фото
    building, photo = session.calls[-2], session.calls[-1]
    assert isinstance(building, AnswerCallbackQuery) and "Строю график" in building.text
    assert isinstance(photo, SendPhoto) and photo.photo.data[:4] == b"\x89PNG"
    assert "USD (доллар США) к гривне" in photo.caption and "месяц" in photo.caption
    await dp.feed_update(bot, cb(Chart(src="nbu", ccy="USD", days=7).pack()))
    assert isinstance(session.calls[-1], EditMessageMedia)

    # по Монобанку истории ещё нет
    await dp.feed_update(bot, cb(Chart(src="mono", ccy="USD", days=30, act="new").pack()))
    answer = session.calls[-1]
    assert isinstance(answer, AnswerCallbackQuery) and "копится" in answer.text

    # после двух записей с разным курсом график по банку строится
    from datetime import timedelta, timezone

    from bot.history import HistoryRecorder
    from tests.test_notifications import FakeProvider
    rec, p = HistoryRecorder(), FakeProvider()
    t0 = datetime.now(timezone.utc) - timedelta(days=2)
    assert await rec.record(sm, p, t0) == 5
    assert await rec.record(sm, p, t0 + timedelta(hours=1)) == 0  # курс не менялся, не пишем
    from bot.services.sources import Source
    p.sale[Source.MONO]["USD"] = Decimal("42.10")
    assert await rec.record(sm, p, t0 + timedelta(days=1)) == 1
    await dp.feed_update(bot, cb(Chart(src="mono", ccy="USD", days=7, act="new").pack()))
    assert isinstance(session.calls[-1], SendPhoto)


async def test_crypto_command_and_button(env):
    dp, bot, session, _ = env
    await dp.feed_update(bot, msg("/crypto"))
    assert "BTC" in session.calls[-1].text and "▲1.5%" in session.calls[-1].text
    await dp.feed_update(bot, cb(Nav(screen="crypto").pack()))
    edit = session.calls[-2]
    assert "Криптовалюты" in edit.text
    buttons = [b.text for row in edit.reply_markup.inline_keyboard for b in row]
    assert "🔄 Обновить" in buttons
