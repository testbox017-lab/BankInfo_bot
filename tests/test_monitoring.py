"""Мониторинг: уведомления админу, обработчик ошибок, проверка источников, планировщик, /status."""
import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Router
from aiogram.filters import Command
from aiogram.methods import AnswerCallbackQuery, SendMessage

from bot import monitoring, notifications
from bot.access import AccessControl
from bot.app import build_dispatcher
from bot.handlers.status import status_text
from bot.history import HistoryRecorder
from bot.monitoring import AdminNotifier, Health, check_sources
from bot.services.cache import TTLCache
from bot.services.sources import Source
from tests.test_flow import RecordingSession, cb, msg
from tests.test_notifications import FakeProvider, Outbox, sm  # noqa: F401  (фикстура sm)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class FreshProvider(FakeProvider):
    """Источник считается живым, пока ok_at свежий."""

    def __init__(self, ok_at):
        super().__init__()
        self.ok_at = dict(ok_at)

    def freshness(self, source):
        return self.ok_at.get(source)


async def test_notifier_throttles_same_key():
    out, clock = Outbox(), Clock()
    n = AdminNotifier(frozenset({1, 2}), out, clock)
    assert await n.notify("k", "раз")
    assert not await n.notify("k", "два")          # повтор сразу же не шлём
    assert await n.notify("other", "другое")        # другой ключ шлём
    clock.t += 31 * 60
    assert await n.notify("k", "три")               # через 30 минут снова можно
    assert sorted(out.messages) == sorted([(1, "раз"), (2, "раз"), (1, "другое"), (2, "другое"), (1, "три"), (2, "три")])


async def test_unhandled_error_answers_user_and_notifies_admin(sm):  # noqa: F811
    out = Outbox()
    notifier = AdminNotifier(frozenset({1}), out)
    dp = build_dispatcher(FakeProvider(), sm, AccessControl(frozenset({1}), frozenset()), notifier)
    boom = Router()

    async def explode(message):
        raise ValueError("сломалось")

    boom.message.register(explode, Command("boom"))
    dp.include_router(boom)
    session = RecordingSession()
    bot = Bot("42:TEST", session=session)

    await dp.feed_update(bot, msg("/boom"))
    assert isinstance(session.calls[-1], SendMessage) and "попробуйте чуть позже" in session.calls[-1].text
    assert len(out.messages) == 1 and "ValueError: сломалось" in out.messages[0][1]

    # ошибка в кнопке: callback получает ответ, «часики» не висят
    dp2 = build_dispatcher(FakeProvider(), sm, frozenset({1}), notifier)

    async def explode_cb(call):
        raise RuntimeError("x")

    dp2.callback_query.register(explode_cb)  # свои хендлеры диспетчера проверяются раньше роутеров
    await dp2.feed_update(bot, cb("whatever"))
    assert isinstance(session.calls[-1], AnswerCallbackQuery) and session.calls[-1].show_alert
    assert session.calls[-1].text == monitoring.ERROR_TEXT
    assert any("RuntimeError" in t for _, t in out.messages)


async def test_check_sources_reports_outage_and_recovery():
    out = Outbox()
    notifier = AdminNotifier(frozenset({1}), out)
    health = Health(started_at=NOW - timedelta(days=1))
    fresh = {s: NOW - timedelta(minutes=5) for s in Source}
    fresh[Source.MONO] = NOW - timedelta(hours=2)
    provider = FreshProvider(fresh)

    await check_sources(provider, health, notifier, NOW)
    assert health.down == {Source.MONO}
    assert len(out.messages) == 1 and "Монобанк" in out.messages[0][1] and "не отвечает" in out.messages[0][1]

    await check_sources(provider, health, notifier, NOW + timedelta(minutes=10))
    assert len(out.messages) == 1  # о том же сбое повторно не пишем

    provider.ok_at[Source.MONO] = NOW + timedelta(minutes=19)
    await check_sources(provider, health, notifier, NOW + timedelta(minutes=20))
    assert health.down == set() and "снова отвечает" in out.messages[-1][1]


async def test_never_answered_source_waits_an_hour_from_start():
    out = Outbox()
    health = Health(started_at=NOW)
    provider = FreshProvider({s: NOW + timedelta(minutes=65) for s in Source if s is not Source.NBU})
    await check_sources(provider, health, AdminNotifier(frozenset({1}), out), NOW + timedelta(minutes=10))
    assert out.messages == []
    await check_sources(provider, health, AdminNotifier(frozenset({1}), out), NOW + timedelta(minutes=70))
    assert health.down == {Source.NBU} and "с запуска бота" in out.messages[0][1]


async def test_tick_runs_other_steps_when_one_fails(sm, monkeypatch):  # noqa: F811
    calls = []

    async def broken_daily(*a):
        calls.append("daily")
        raise RuntimeError("db down")

    async def alerts(*a):
        calls.append("alerts")
        return 0

    monkeypatch.setattr(notifications, "send_daily", broken_daily)
    monkeypatch.setattr(notifications, "check_alerts", alerts)
    out = Outbox()
    notifier = AdminNotifier(frozenset({1}), out)
    kyiv_now = datetime(2026, 12, 1, 9, 10, tzinfo=notifications.KYIV)
    await notifications.tick(sm, FakeProvider(), out, 10, kyiv_now, HistoryRecorder(), Health(), notifier)
    assert calls == ["daily", "alerts"]
    assert any("рассылка" in text for _, text in out.messages)


async def test_supervise_restarts_crashed_task():
    runs = []
    out = Outbox()

    async def flaky():
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("упал")
        await asyncio.sleep(3600)

    task = asyncio.create_task(notifications.supervise("тест", flaky, AdminNotifier(frozenset({1}), out), retry_delay=0))
    for _ in range(50):
        await asyncio.sleep(0)
        if len(runs) == 2:
            break
    task.cancel()
    assert len(runs) == 2 and "перезапущена" in out.messages[0][1]


def test_heartbeat_touches_file(tmp_path, monkeypatch):
    hb = tmp_path / "hb"
    monkeypatch.setattr(monitoring, "HEARTBEAT_FILE", hb)
    h = Health()
    h.beat(NOW)
    assert hb.exists() and h.last_tick == NOW


async def test_cache_remembers_last_successful_fetch_time():
    clock, wall = Clock(), Clock()
    cache = TTLCache(10, clock=clock, wall=wall)
    assert cache.fetched_at("k") is None
    wall.t = 1000
    await cache.get_or_fetch("k", lambda: asyncio.sleep(0, "v"))
    clock.t, wall.t = 20, 2000

    async def fail():
        raise RuntimeError

    assert await cache.get_or_fetch("k", fail) == "v"
    assert cache.fetched_at("k") == 1000  # ошибка не сдвигает время успешного ответа


async def test_status_text(sm, tmp_path, monkeypatch):  # noqa: F811
    from bot.handlers import status
    (tmp_path / "version").write_text("abc123 от 01.12.2026 15:00: Мониторинг")
    (tmp_path / "backup-status").write_text("01.12.2026 05:30 OK, 12 КБ")
    (tmp_path / "restore-status").write_text("01.12.2026 06:00 OK: bankinfo-1.dump восстанавливается")
    monkeypatch.setattr(status, "RUN_DIR", tmp_path)
    health = Health(started_at=NOW - timedelta(hours=3), last_tick=NOW - timedelta(seconds=30))
    health.down.add(Source.MONO)
    provider = FreshProvider({Source.PRIVAT_CASH: NOW - timedelta(minutes=4), Source.MONO: NOW - timedelta(hours=2)})
    async with sm() as s:
        text = await status_text(provider, health, s, NOW)
    assert "abc123" in text and "3 ч 0 мин назад" in text and "только что" in text
    assert "⚠️ Монобанк: 2 ч 0 мин назад" in text and "✅ ПриватБанк, наличный: 4 мин назад" in text
    assert "НБУ, официальный: ещё не запрашивали" in text
    assert "05:30 OK" in text and "Пользователей: 0" in text
    assert "Проверка восстановления: 01.12.2026 06:00 OK" in text


async def test_status_only_for_admins(sm):  # noqa: F811
    session = RecordingSession()
    bot = Bot("42:TEST", session=session)
    dp = build_dispatcher(FakeProvider(), sm, AccessControl(frozenset({1, 3}), frozenset({3})))
    await dp.feed_update(bot, msg("/status"))  # пользователь 1 не админ
    assert session.calls == []
    dp = build_dispatcher(FakeProvider(), sm, AccessControl(frozenset({1}), frozenset({1})))
    await dp.feed_update(bot, msg("/status"))
    assert "Состояние бота" in session.calls[-1].text


async def test_transient_network_errors_alert_only_when_persistent(sm):  # noqa: F811
    import aiohttp
    from aiogram.exceptions import TelegramNetworkError

    out, clock = Outbox(), Clock()
    notifier = AdminNotifier(frozenset({1}), out, clock)
    dp = build_dispatcher(FakeProvider(), sm, AccessControl(frozenset({1}), frozenset()), notifier)
    errors: list[Exception] = []
    flaky = Router()

    async def fail(message):
        raise errors.pop(0)

    flaky.message.register(fail, Command("net"))
    dp.include_router(flaky)
    bot = Bot("42:TEST", session=RecordingSession())

    # разовый обрыв связи с Telegram — админа не тревожим
    errors.append(TelegramNetworkError(None, "Cannot connect to host api.telegram.org:443 [Connection reset by peer]"))
    await dp.feed_update(bot, msg("/net"))
    assert out.messages == []

    # редкие сбои, разнесённые во времени, тоже не повод
    for _ in range(4):
        clock.t += 11 * 60
        errors.append(aiohttp.ServerDisconnectedError())
        await dp.feed_update(bot, msg("/net"))
    assert out.messages == []

    # а пять за несколько минут — уже проблема со связью
    for _ in range(4):
        clock.t += 60
        errors.append(TimeoutError("timeout"))
        await dp.feed_update(bot, msg("/net"))
    assert len(out.messages) == 1 and "Проблемы со связью" in out.messages[0][1]

    # обычная ошибка в коде по-прежнему приходит сразу
    errors.append(KeyError("bug"))
    await dp.feed_update(bot, msg("/net"))
    assert len(out.messages) == 2 and "Ошибка в боте" in out.messages[1][1]


def test_is_transient_follows_cause():
    from bot.monitoring import is_transient

    try:
        try:
            raise ConnectionResetError("reset")
        except ConnectionResetError as e:
            raise RuntimeError("wrapped") from e
    except RuntimeError as wrapped:
        assert is_transient(wrapped)
    assert not is_transient(ValueError("bug"))


async def test_late_answer_to_button_is_not_an_error(sm):  # noqa: F811
    from aiogram.exceptions import TelegramBadRequest

    out = Outbox()
    notifier = AdminNotifier(frozenset({1}), out)
    dp = build_dispatcher(FakeProvider(), sm, frozenset({1}), notifier)

    async def slow(call):
        raise TelegramBadRequest(None, "Bad Request: query is too old and response timeout expired or query ID is invalid")

    dp.callback_query.register(slow)
    session = RecordingSession()
    await dp.feed_update(Bot("42:TEST", session=session), cb("whatever"))
    assert out.messages == []  # админа не тревожим
    assert not any(isinstance(c, AnswerCallbackQuery) for c in session.calls)  # отвечать уже поздно


async def test_not_modified_screen_is_not_an_error(sm):  # noqa: F811
    """Нажали номер текущей страницы в /users или два админа одобрили один запрос: экран тот же."""
    from aiogram.exceptions import TelegramBadRequest

    out = Outbox()
    notifier = AdminNotifier(frozenset({1}), out)
    dp = build_dispatcher(FakeProvider(), sm, frozenset({1}), notifier)

    async def same(call):
        raise TelegramBadRequest(None, "Bad Request: message is not modified: specified new message content and "
                                       "reply markup are exactly the same as a current content and reply markup")

    dp.callback_query.register(same)
    session = RecordingSession()
    await dp.feed_update(Bot("42:TEST", session=session), cb("whatever"))
    assert out.messages == []  # админа не тревожим
    (answer,) = [c for c in session.calls if isinstance(c, AnswerCallbackQuery)]
    assert not answer.show_alert and not answer.text  # без «Что-то пошло не так»
