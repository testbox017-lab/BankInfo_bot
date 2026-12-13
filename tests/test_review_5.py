"""Пятое ревью: кнопки в «недоступных» старых сообщениях, курсы Привата не к гривне, проверка чисел в .env."""
from decimal import Decimal

import pytest
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageMedia, SendMessage, SendPhoto
from aiogram.types import CallbackQuery, InaccessibleMessage, Update

from bot import config as config_mod
from bot.access import Access
from bot.chart_cache import ChartCache
from bot.db import repo
from bot.handlers import charts as charts_handlers
from bot.keyboards import Chart
from bot.services import privat
from tests.test_flow import CHAT, USER, env  # noqa: F401  (фикстура env)


def old_cb(data: str) -> Update:
    old = InaccessibleMessage(chat=CHAT, message_id=5)
    return Update(update_id=11, callback_query=CallbackQuery(
        id="c", from_user=USER, chat_instance="i", message=old, data=data))


def test_privat_skips_zero_and_non_uah_rates():
    rates = privat.parse_rates([
        {"ccy": "USD", "base_ccy": "UAH", "buy": "41.1", "sale": "41.6"},
        {"ccy": "EUR", "base_ccy": "UAH", "buy": "0", "sale": "0"},
        {"ccy": "BTC", "base_ccy": "USD", "buy": "90000", "sale": "95000"},
    ])
    assert [(r.ccy, r.sale) for r in rates] == [("USD", Decimal("41.6"))]


@pytest.mark.parametrize(("value", "ok"), [("", 10), ("15", 15), ("0", None), ("abc", None)])
def test_alert_check_minutes_validated(monkeypatch, value, ok):
    monkeypatch.setenv("BOT_TOKEN", "1:x")
    monkeypatch.setenv("ALLOWED_USERS", "1")
    monkeypatch.setenv("ALERT_CHECK_MINUTES", value)
    if ok is None:
        with pytest.raises(RuntimeError, match="ALERT_CHECK_MINUTES"):
            config_mod.load_config()
    else:
        assert config_mod.load_config().alert_check_minutes == ok


async def test_approve_from_old_message_still_tells_user(env):  # noqa: F811
    dp, bot, session, sm = env
    async with sm() as s:
        await repo.save_access_request(s, 77, 77, "Олег", None)
    await dp.feed_update(bot, old_cb(Access(action="approve", user_id=77).pack()))
    sent = [c for c in session.calls if isinstance(c, SendMessage)]
    assert any(c.chat_id == CHAT.id and "Доступ открыт" in c.text for c in sent)  # экран админа новым сообщением
    assert any(c.chat_id == 77 for c in sent)  # и сам пользователь узнал о решении
    async with sm() as s:
        assert (await repo.get_access(s, 77)).status == "approved"


async def test_chart_buttons_on_old_message(env, monkeypatch):  # noqa: F811
    dp, bot, session, _ = env
    monkeypatch.setattr(charts_handlers, "render", lambda *a, **kw: b"png")
    monkeypatch.setattr(charts_handlers, "CACHE", ChartCache())

    await dp.feed_update(bot, old_cb(Chart(src="nbu", ccy="USD", days=30, act="close").pack()))
    assert not any(isinstance(c, DeleteMessage) for c in session.calls)
    assert isinstance(session.calls[-1], AnswerCallbackQuery) and not session.calls[-1].show_alert

    await dp.feed_update(bot, old_cb(Chart(src="nbu", ccy="USD", days=7).pack()))
    assert not any(isinstance(c, EditMessageMedia) for c in session.calls)
    photos = [c for c in session.calls if isinstance(c, SendPhoto)]
    assert photos and photos[-1].chat_id == CHAT.id
