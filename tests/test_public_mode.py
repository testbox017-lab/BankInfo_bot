"""Открытый режим (PUBLIC_BOT=1): блокировка по ID, счётчики в /users, лимит частоты, паузы рассылки."""
import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import AnswerCallbackQuery, SendMessage

from bot import notifications
from bot.access import AccessControl
from bot.app import build_dispatcher
from bot.config import load_config
from bot.db import repo
from bot.db.engine import create_tables, make_engine, make_sessionmaker
from bot.db.models import Base
from bot.keyboards import Nav
from bot.throttle import TOO_OFTEN, Throttle
from tests.test_flow import DB_URL, STRANGER, RecordingSession, cb_from, msg
from tests.test_notifications import FakeProvider


async def _env(rate_limit: int = 0):
    engine = make_engine(DB_URL)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
    await create_tables(engine)
    sm = make_sessionmaker(engine)
    access = AccessControl(frozenset(), frozenset({1}), public=True)
    await access.load(sm)
    session = RecordingSession()
    bot = Bot("42:TEST", session=session)
    dp = build_dispatcher(FakeProvider(), sm, access, rate_limit_per_min=rate_limit)
    return engine, sm, access, session, bot, dp


@pytest.fixture
async def public():
    engine, sm, access, session, bot, dp = await _env()
    yield dp, bot, session, sm, access
    await engine.dispose()


async def test_anyone_can_use_public_bot_until_banned(public):
    dp, bot, session, sm, access = public
    await dp.feed_update(bot, msg("/rates", STRANGER))
    assert "ПриватБанк" in session.calls[-1].text

    await dp.feed_update(bot, msg("/ban 2"))
    assert "заблокирован" in session.calls[-1].text
    async with sm() as s:
        assert await repo.get_user(s, 2) is None  # рассылка и уведомления удалены вместе с записью
        assert (await repo.get_access(s, 2)).status == "denied"
    await dp.feed_update(bot, msg("/rates", STRANGER))
    assert session.calls[-1].text == "Доступ к боту закрыт."

    await dp.feed_update(bot, msg("/unban 2"))
    assert "возвращён" in session.calls[-1].text
    await dp.feed_update(bot, msg("/rates", STRANGER))
    assert "ПриватБанк" in session.calls[-1].text


async def test_ban_survives_restart_and_protects_admins(public):
    dp, bot, session, sm, access = public
    await dp.feed_update(bot, msg("/ban 777"))  # человек ещё не писал боту
    await dp.feed_update(bot, msg("/ban 1"))
    assert "нельзя" in session.calls[-1].text
    await dp.feed_update(bot, msg("/ban abc"))
    assert "Укажите Telegram ID" in session.calls[-1].text

    fresh = AccessControl(frozenset(), frozenset({1}), public=True)
    await fresh.load(sm)
    assert not fresh.allowed(777) and fresh.allowed(1) and fresh.allowed(5)


async def test_strangers_cannot_ban(public):
    dp, bot, session, sm, access = public
    await dp.feed_update(bot, msg("/ban 5", STRANGER))
    assert not any(isinstance(c, SendMessage) for c in session.calls)
    assert access.allowed(5)


async def test_users_screen_shows_counts_in_public_mode(public):
    dp, bot, session, sm, access = public
    await dp.feed_update(bot, msg("/start", STRANGER))
    await dp.feed_update(bot, msg("/ban 3"))
    await dp.feed_update(bot, msg("/users"))
    text = session.calls[-1].text
    assert "открыт для всех" in text and "Всего пользователей: 2" in text  # админ и Олег
    assert "♻️" in str(session.calls[-1].reply_markup)  # заблокированного можно вернуть кнопкой


async def test_rate_limit_answers_instead_of_running_handler():
    engine, sm, access, session, bot, dp = await _env(rate_limit=6)
    try:
        for _ in range(12):
            await dp.feed_update(bot, cb_from(Nav(screen="menu").pack(), STRANGER))
        answers = [c for c in session.calls if isinstance(c, AnswerCallbackQuery)]
        assert any(a.text == TOO_OFTEN for a in answers)
        # админа лимит не касается
        session.calls.clear()
        for _ in range(12):
            await dp.feed_update(bot, msg("/rates"))
        assert not any(getattr(c, "text", None) == TOO_OFTEN for c in session.calls)
    finally:
        await engine.dispose()


def test_throttle_bucket_refills_and_warns_once():
    now = [0.0]
    t = Throttle(per_minute=60, burst=3, clock=lambda: now[0])
    assert [t.hit(1) for _ in range(4)] == [True, True, True, False]
    assert t.hit(2)  # у каждого своё ведро
    now[0] += 1.0  # 1 запрос в секунду
    assert t.hit(1) and not t.hit(1)


def test_throttle_forgets_idle_users():
    now = [0.0]
    t = Throttle(per_minute=60, burst=3, clock=lambda: now[0])
    t.MAX_TRACKED = 10
    for uid in range(10):
        t.hit(uid)
    now[0] += 100
    t.hit(99)
    assert len(t._buckets) == 1


def test_rate_limit_from_env(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "42:x")
    monkeypatch.setenv("PUBLIC_BOT", "1")
    monkeypatch.delenv("RATE_LIMIT_PER_MIN", raising=False)
    assert load_config().rate_limit_per_min == 30
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "0")
    assert load_config().rate_limit_per_min == 0


async def test_send_waits_when_telegram_asks(monkeypatch):
    slept = []

    async def fake_sleep(sec):
        slept.append(sec)

    monkeypatch.setattr(notifications.asyncio, "sleep", fake_sleep)
    sent = []

    async def send(chat_id, text, reply_markup=None):
        if not sent:
            sent.append(None)
            raise TelegramRetryAfter(method=None, message="flood", retry_after=3)
        sent.append(chat_id)

    assert await notifications._safe_send(send, 10, "hi")
    assert slept == [3] and sent == [None, 10]


async def test_users_screen_lists_who_connected_and_admin_is_told(public):
    from aiogram.types import User

    from bot.monitoring import AdminNotifier
    dp, bot, session, sm, access = public
    told = []

    async def send(chat_id, text, reply_markup=None):
        told.append((chat_id, text))

    dp["notifier"] = AdminNotifier(access.admins, send)
    # уведомления о новых включаются в build_dispatcher; здесь включаем их у уже собранного DbMiddleware
    for observer in (dp.message, dp.callback_query):
        for mw in observer.outer_middleware:
            if hasattr(mw, "notify_new_users"):
                mw.notify_new_users = True
    anna = User(id=7, is_bot=False, first_name="Анна", last_name="К", username="anna")
    await dp.feed_update(bot, msg("/start", anna))
    await dp.feed_update(bot, msg("/menu", anna))  # повторно о том же человеке не пишем
    assert len(told) == 1 and told[0][0] == 1 and "Анна К (@anna)" in told[0][1] and "<code>7</code>" in told[0][1]

    await dp.feed_update(bot, msg("/users"))  # сам админ новым пользователем не объявляется
    assert len(told) == 1
    text = session.calls[-1].text
    assert "Последние подключившиеся" in text and "Анна К @anna, ID <code>7</code>" in text
    async with sm() as s:
        assert (await repo.get_user(s, 7)).name == "Анна К"
