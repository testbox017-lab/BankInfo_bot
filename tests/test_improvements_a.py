"""Улучшения после пятого ревью: быстрый ответ при зависшем сайте, обменники только для справки,
выход из брошенного ввода, удалённые чаты как заблокировавшие бота."""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal

from aiogram.exceptions import TelegramBadRequest

from bot import input_state, notifications
from bot.formatting import best_of
from bot.keyboards import Settings
from bot.services.cache import TTLCache
from bot.services.models import CurrencyRate
from bot.services.sources import Source
from tests.test_flow import cb, env, msg  # noqa: F401  (фикстура env)

NOW = datetime(2026, 12, 13, 10, tzinfo=timezone.utc)


async def test_slow_source_answers_with_old_value_and_refreshes_in_background():
    now = [0.0]
    cache = TTLCache(10, clock=lambda: now[0])
    cache.STALE_WAIT = 0.05
    calls = 0
    release = asyncio.Event()

    async def slow():
        nonlocal calls
        calls += 1
        if calls == 1:
            return "old"
        await release.wait()
        return "new"

    assert await cache.get_or_fetch("k", slow) == "old"
    now[0] = 11
    # Сайт завис: оба нажатия сразу получают прошлое значение, а запрос к сайту один
    assert await asyncio.gather(cache.get_or_fetch("k", slow), cache.get_or_fetch("k", slow)) == ["old", "old"]
    assert calls == 2
    release.set()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert await cache.get_or_fetch("k", slow) == "new"
    cache.cancel()


async def test_failed_background_refresh_keeps_old_value_and_pauses():
    now = [0.0]
    cache = TTLCache(10, clock=lambda: now[0])
    calls = 0

    async def flaky():
        nonlocal calls
        calls += 1
        if calls > 1:
            raise TimeoutError
        return "v"

    assert await cache.get_or_fetch("k", flaky) == "v"
    now[0] = 11
    assert await cache.get_or_fetch("k", flaky) == "v"
    now[0] = 30
    assert await cache.get_or_fetch("k", flaky) == "v" and calls == 2  # минуту после сбоя не ходим


def test_exchangers_average_is_never_best():
    usd = CurrencyRate("USD", "UAH", Decimal("41.0"), Decimal("41.5"))
    avg = CurrencyRate("USD", "UAH", Decimal("41.6"), Decimal("41.7"))
    found = best_of([(Source.PRIVAT_CASH, usd, NOW), (Source.EXCHANGE, avg, NOW)], NOW)
    assert found == ([Source.PRIVAT_CASH], Decimal("41.5"), [Source.PRIVAT_CASH], Decimal("41.0"))
    assert best_of([(Source.EXCHANGE, avg, NOW)], NOW) is None


async def test_quick_query_leaves_custom_threshold_input(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, cb(Settings(action="alert_custom", value="cash|USD|sale").pack()))
    await dp.feed_update(bot, msg("100 usd"))
    assert "100.00 USD → UAH" in session.calls[-1].text
    await dp.feed_update(bot, msg("41"))  # режим ввода порога закончился
    assert "Готово" not in session.calls[-1].text and "Не понял порог" not in session.calls[-1].text


async def test_old_input_modes_expire(env, monkeypatch):  # noqa: F811
    dp, bot, session, _ = env
    clock = [1000.0]
    monkeypatch.setattr(input_state, "now", lambda: clock[0])
    await dp.feed_update(bot, cb(Settings(action="alert_custom", value="cash|USD|sale").pack()))
    clock[0] += input_state.INPUT_TTL + 1
    await dp.feed_update(bot, msg("привет"))
    assert "Не понял сообщение" in session.calls[-1].text  # обычный ответ, а не «Не понял порог»

    await dp.feed_update(bot, msg("/convert"))
    clock[0] += input_state.INPUT_TTL + 1
    await dp.feed_update(bot, msg("2500"))
    assert "Не понял сообщение" in session.calls[-1].text


async def test_deleted_chat_counts_as_blocked():
    async def send(chat_id, text, reply_markup=None):
        raise TelegramBadRequest(method=None, message="Bad Request: chat not found")

    assert await notifications._safe_send(send, 10, "hi") == notifications.BLOCKED

    async def other(chat_id, text, reply_markup=None):
        raise TelegramBadRequest(method=None, message="Bad Request: can't parse entities")

    assert await notifications._safe_send(other, 10, "hi") == notifications.SENT
