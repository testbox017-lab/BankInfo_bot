"""/help и кэш картинок графиков."""
from datetime import datetime, timedelta, timezone

from aiogram.methods import SendMessage, SendPhoto
from aiogram.types import Message, PhotoSize

from bot.chart_cache import ChartCache, chart_key
from bot.handlers import charts as charts_handlers
from bot.history import ChartData, Series
from tests.test_flow import env, msg  # noqa: F401  (фикстура env)

T0 = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)


def data(last=42.0, end=T0):
    xs = [T0 - timedelta(days=i) for i in range(3, -1, -1)]
    return ChartData([Series("НБУ", xs, [41.0, 41.5, 41.7, last])], xs[0], end)


def test_key_changes_only_with_data_or_hour():
    k = chart_key("USD", data())
    assert k == chart_key("USD", data(end=T0 + timedelta(minutes=20)))
    assert k != chart_key("USD", data(end=T0 + timedelta(hours=1)))
    assert k != chart_key("USD", data(last=42.1))
    assert k != chart_key("EUR", data())


def test_lru():
    c = ChartCache(size=2)
    c.put("a", b"1")
    c.put("b", b"2")
    assert c.get("a").png == b"1"  # «a» свежее, вытеснится «b»
    c.put("c", b"3")
    assert c.get("b") is None and c.get("a") is not None and len(c) == 2


async def test_help(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, msg("/help"))
    call = session.calls[-1]
    assert isinstance(call, SendMessage) and "/compare" in call.text and "100 usd" in call.text


async def test_chart_rendered_once_then_sent_by_file_id(env, monkeypatch):  # noqa: F811
    dp, bot, session, _ = env
    renders = []

    def fake_render(d, title, tz, footer=""):
        renders.append(title)
        return b"png"

    monkeypatch.setattr(charts_handlers, "render", fake_render)
    monkeypatch.setattr(charts_handlers, "CACHE", ChartCache())

    await dp.feed_update(bot, msg("/chart"))
    first = session.calls[-1]
    assert isinstance(first, SendPhoto) and not isinstance(first.photo, str)
    entry = next(iter(charts_handlers.CACHE._items.values()))
    # RecordingSession не возвращает настоящее сообщение: file_id задаём как сделал бы Telegram
    charts_handlers._remember_file_id(entry, Message.model_construct(
        photo=[PhotoSize(file_id="FID", file_unique_id="u", width=1, height=1)]))
    await dp.feed_update(bot, msg("/chart"))
    second = session.calls[-1]
    assert isinstance(second, SendPhoto) and second.photo == "FID"
    assert len(renders) == 1


def test_chart_key_ignores_seconds_of_now_point():
    from datetime import datetime, timezone

    from bot.chart_cache import chart_key
    from bot.history import ChartData, Series

    def data(now):
        xs = [datetime(2026, 12, 1, tzinfo=timezone.utc), now]
        return ChartData([Series("Курс", xs, [41.0, 41.0])], xs[0], now)

    a = chart_key("t", data(datetime(2026, 12, 2, 8, 8, 59, tzinfo=timezone.utc)))
    b = chart_key("t", data(datetime(2026, 12, 2, 8, 9, 1, tzinfo=timezone.utc)))
    assert a == b
