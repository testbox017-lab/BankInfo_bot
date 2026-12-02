"""/ping: проверка связи с Telegram, базой и источниками (без сети)."""
from datetime import datetime, time, timedelta, timezone

from aiogram import Bot
from aiogram.methods import EditMessageText, GetMe, SendMessage

from bot.access import AccessControl
from bot.app import build_dispatcher
from bot.db.models import User
from bot.handlers import ping
from bot.monitoring import Health
from bot.services.sources import Source
from tests.test_flow import RecordingSession, cb, msg
from tests.test_monitoring import FreshProvider
from tests.test_notifications import FakeProvider, sm  # noqa: F401  (фикстура sm)

NOW = datetime(2026, 12, 2, 9, 22, 24, tzinfo=timezone.utc)  # 11:22:24 по Киеву, среда


async def ok_probe(target):
    return min(target.ok), 120


def test_next_digest_respects_weekdays():
    friday_evening = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)  # 22:00 Киев, пятница
    assert ping.next_digest([(time(9, 0), True)], friday_evening).strftime("%d.%m %H:%M") == "07.12 09:00"
    assert ping.next_digest([(time(9, 0), False), (time(23, 30), False)], friday_evening).strftime("%H:%M") == "23:30"
    assert ping.next_digest([], friday_evening) is None


def test_duration():
    assert ping.duration(26 * 3600 + 5) == "1 дн 2 ч"
    assert ping.duration(3 * 3600 + 7 * 60) == "3 ч 7 мин"
    assert ping.duration(59) == "0 мин"


async def test_ping_text_all_ok(sm, tmp_path, monkeypatch):  # noqa: F811
    from bot.handlers import status
    (tmp_path / "version").write_text("4cabe10 от 01.12.2026")
    monkeypatch.setattr(status, "RUN_DIR", tmp_path)
    async with sm() as s:
        s.add_all([User(id=1, chat_id=1, daily_time=time(14, 30)), User(id=2, chat_id=2, daily_time=time(8, 0))])
        await s.commit()
    health = Health(started_at=NOW - timedelta(hours=26), last_tick=NOW - timedelta(seconds=20))
    provider = FreshProvider({Source.PRIVAT_CASH: NOW - timedelta(seconds=13), Source.PRIVAT_CASHLESS: NOW - timedelta(minutes=5)})
    bot = Bot("42:TEST", session=RecordingSession())
    async with sm() as s:
        text = await ping.ping_text(provider, health, s, bot, ok_probe, NOW)
    assert text.startswith("📡 <b>Связь в порядке</b>")
    assert "аптайм бота 1 дн 2 ч" in text and "09:22:24 UTC · 11:22:24 Киев (02.12.2026)" in text
    assert "🟢 ПриватБанк (API): HTTP 200, 120 мс · курсы 13 с назад" in text
    assert "🟢 Ощадбанк (сайт): HTTP 404, 120 мс" in text
    assert "🟢 Рассылки: работают, со сводкой 2, ближайшая 02.12 14:30 (Киев)" in text
    assert "🟢 Telegram API" in text and "🟢 База данных" in text and "4cabe10" in text


async def test_ping_text_reports_failures(sm):  # noqa: F811
    async def probe(target):
        if target.title.startswith("ПУМБ"):
            raise TimeoutError
        if target.title.startswith("Укрсиб"):
            return 403, 80
        if target.title.startswith("Монобанк"):
            return 429, 50
        return 200, 10

    health = Health(started_at=NOW - timedelta(hours=1), last_tick=NOW - timedelta(minutes=10))
    bot = Bot("42:TEST", session=RecordingSession())
    async with sm() as s:
        text = await ping.ping_text(FakeProvider(), health, s, bot, probe, NOW)
    assert text.startswith("📡 <b>Есть проблемы со связью</b>")
    assert "🔴 ПУМБ (сайт): нет ответа за 8 с" in text
    assert "🔴 Укрсиббанк (сайт): HTTP 403, 80 мс" in text
    assert "🟡 Монобанк (API): HTTP 429, 50 мс (лимит запросов, API доступен)" in text
    assert "🔴 Рассылки: планировщик молчит с 11:12" in text


async def test_ping_command_and_button(sm, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ping, "PROBE", ok_probe)
    session = RecordingSession()
    bot = Bot("42:TEST", session=session)
    dp = build_dispatcher(FakeProvider(), sm, AccessControl(frozenset({1, 3}), frozenset({3})))
    await dp.feed_update(bot, msg("/ping"))  # пользователь 1 не админ
    assert session.calls == []

    dp = build_dispatcher(FakeProvider(), sm, AccessControl(frozenset({1}), frozenset({1})))
    await dp.feed_update(bot, msg("/ping"))
    assert isinstance(session.calls[0], SendMessage) and "Проверяю" in session.calls[0].text
    assert any(isinstance(c, GetMe) for c in session.calls)
    edit = session.calls[-1]
    assert isinstance(edit, EditMessageText) and "Связь" in edit.text
    assert edit.reply_markup.inline_keyboard[0][0].callback_data == ping.Ping().pack()

    session.calls.clear()
    await dp.feed_update(bot, cb(ping.Ping().pack()))
    assert isinstance(session.calls[-1], EditMessageText) and "Проверить снова" in str(session.calls[-1].reply_markup)
