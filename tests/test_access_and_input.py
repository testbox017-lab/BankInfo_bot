"""Закрытый по умолчанию доступ, возврат доступа, сброс режима конвертера, проверка callback-данных."""
import pytest
from aiogram.methods import AnswerCallbackQuery, SendMessage

from bot.access import Access, AccessControl
from bot.app import build_dispatcher
from bot.config import load_config
from bot.db import repo
from bot.keyboards import Conv, Nav, Settings
from bot.monitoring import AdminNotifier
from tests.test_flow import STRANGER, cb, cb_from, env, msg  # noqa: F401  (фикстура env)
from tests.test_notifications import FakeProvider, Outbox


def test_config_refuses_to_open_bot_by_accident(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "42:x")
    monkeypatch.setenv("ALLOWED_USERS", "")
    monkeypatch.setenv("ADMIN_IDS", "")
    monkeypatch.delenv("PUBLIC_BOT", raising=False)
    with pytest.raises(RuntimeError, match="PUBLIC_BOT"):
        load_config()
    monkeypatch.setenv("PUBLIC_BOT", "1")
    assert load_config().public
    monkeypatch.setenv("ALLOWED_USERS", "1, 2")
    monkeypatch.delenv("PUBLIC_BOT")
    cfg = load_config()
    assert cfg.allowed_users == {1, 2} and not cfg.public
    monkeypatch.setenv("ADMIN_IDS", "1;2")
    with pytest.raises(RuntimeError, match="ADMIN_IDS"):
        load_config()


def test_empty_lists_do_not_mean_open():
    assert not AccessControl(frozenset(), frozenset()).allowed(5)
    assert AccessControl(frozenset(), frozenset(), public=True).allowed(5)


async def test_admin_restores_denied_user(env):  # noqa: F811
    dp, bot, session, sm = env
    await dp.feed_update(bot, cb_from(Access(action="request").pack(), STRANGER))
    await dp.feed_update(bot, cb(Access(action="deny", user_id=2).pack()))
    await dp.feed_update(bot, msg("/rates", STRANGER))
    assert session.calls[-1].text == "Доступ к боту закрыт."

    await dp.feed_update(bot, msg("/users"))
    assert "♻️ Олег @oleg" in str(session.calls[-1].reply_markup)
    await dp.feed_update(bot, cb(Access(action="restore", user_id=2).pack()))
    note = next(c for c in reversed(session.calls) if isinstance(c, SendMessage) and c.chat_id == 2)
    assert "открыт" in note.text and "Курсы валют" in str(note.reply_markup)  # сразу меню, без /start
    await dp.feed_update(bot, msg("/rates", STRANGER))
    assert "ПриватБанк" in session.calls[-1].text
    async with sm() as s:
        assert (await repo.get_access(s, 2)).status == "approved"


async def test_converter_stops_waiting_for_amount_after_leaving(env):  # noqa: F811
    dp, bot, session, _ = env
    await dp.feed_update(bot, msg("/convert"))
    await dp.feed_update(bot, msg("2500"))
    assert "2 500.00 UAH" in session.calls[-1].text  # в конвертере сумма считается

    await dp.feed_update(bot, cb(Nav(screen="menu").pack()))  # ушёл в меню
    await dp.feed_update(bot, msg("привет"))
    assert "Не понял сумму" not in session.calls[-1].text  # обычный текст больше не читается как сумма

    await dp.feed_update(bot, msg("/convert"))
    await dp.feed_update(bot, msg("/rates"))  # другая команда тоже выводит из конвертера
    await dp.feed_update(bot, msg("100"))
    assert "Не понял сообщение" in session.calls[-1].text  # число без валюты вне конвертера: подсказка


async def test_forged_callback_data_is_rejected_quietly(env):  # noqa: F811
    dp, bot, session, sm = env
    out = Outbox()
    dp2 = build_dispatcher(FakeProvider(), sm, frozenset({1}), AdminNotifier(frozenset({1}), out))
    for data in [
        "set:alert_thr:cash|USD|sale|p99999",  # порог, которого нет на кнопках
        "set:alert_thr:cash|USD|sale|a-1",     # отрицательный порог
        "set:alert_thr:cash|USD|both|a42",     # неизвестный курс
        "set:daily_set:2599",                  # время 25:99
        "cv:evil:USD:buy:",                    # неизвестный источник
        "ch:nbu:USD:3:edit",                   # неизвестный период
        Settings(action="alert_kind", value="cash").pack().replace("cash", "x" * 5),
    ]:
        await dp2.feed_update(bot, cb(data))
        assert isinstance(session.calls[-1], AnswerCallbackQuery) and "устарела" in session.calls[-1].text
    assert out.messages == []  # это не ошибка бота, админа не дёргаем
    async with sm() as s:
        assert await repo.list_alerts(s, 1) == []
    # настоящие кнопки работают
    await dp2.feed_update(bot, cb(Conv(src="cash", ccy="USD", dir="buy", amount="1000").pack()))
    assert "UAH" in session.calls[-2].text
