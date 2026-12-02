"""Локализация: у каждой строки есть перевод, язык выбирается и сохраняется."""
import ast
import pathlib
import re
from datetime import datetime, time
from decimal import Decimal

import pytest
from aiogram.methods import EditMessageText
from aiogram.types import CallbackQuery, Message, Update, User

from bot import i18n
from bot.constants import KYIV
from bot.db import repo
from bot.formatting import format_rates
from bot.i18n import _, detect, use_lang
from bot.keyboards import Settings, main_menu
from bot.locales.uk import UK
from bot.services.models import CurrencyRate
from bot.services.sources import Source
from tests.test_flow import CHAT, env, msg  # noqa: F401  (фикстура env)
from tests.test_notifications import sm  # noqa: F401  (фикстура sm)

BOT = pathlib.Path(__file__).parent.parent / "bot"


def _marked_strings() -> list[tuple[str, int, str]]:
    found = []
    for path in BOT.rglob("*.py"):
        if "locales" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("_", "N_")
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                found.append((path.name, node.lineno, node.args[0].value))
    return found


def test_every_marked_string_has_translation():
    missing = [f"{f}:{line} {text!r}" for f, line, text in _marked_strings() if text not in UK]
    assert not missing, "Нет украинского перевода:\n" + "\n".join(missing)


def test_placeholders_match():
    field = re.compile(r"{(\w*)}")
    for ru, uk in UK.items():
        assert sorted(field.findall(ru)) == sorted(field.findall(uk)), ru


def test_no_unused_translations():
    used = {text for _f, _l, text in _marked_strings()}
    assert not set(UK) - used, set(UK) - used


def test_detect_and_switch():
    assert detect("uk") == "uk" and detect("uk-UA") == "uk"
    assert detect("ru") == "ru" and detect("en") == "ru" and detect(None) == "ru"
    assert _("🔄 Обновить") == "🔄 Обновить"
    with use_lang("uk"):
        assert _("🔄 Обновить") == "🔄 Оновити"
        assert Source.EXCHANGE.title == "Обмінники, середній по Україні"
        with use_lang("bad"):
            assert i18n.get_lang() == "ru"
    assert i18n.get_lang() == "ru"


def test_screens_in_ukrainian():
    rates = [CurrencyRate("USD", "UAH", Decimal("41.1"), Decimal("41.6"))]
    now = datetime(2026, 12, 2, 10, 0)
    with use_lang("uk"):
        text = format_rates(rates, Source.PRIVAT_CASH, now)
        buttons = [b.text for row in main_menu().inline_keyboard for b in row]
    assert "Курси: ПриватБанк, готівковий" in text and "купівля 41.10 / продаж 41.60" in text
    assert "💵 Курси валют" in buttons and "⚙️ Розсилка та сповіщення" in buttons


def test_lang_callback_validation():
    assert Settings(action="lang_set", value="uk").value == "uk"
    with pytest.raises(ValueError):
        Settings(action="lang_set", value="en")


async def test_user_lang_saved(sm):  # noqa: F811
    async with sm() as s:
        user = await repo.upsert_user(s, 1, 100, "a", "uk")
        assert user.lang == "uk"
        await repo.set_user_lang(s, 1, "ru")
        # Выбор пользователя не перетирается языком Telegram
        user = await repo.upsert_user(s, 1, 100, "a", "uk")
        assert user.lang == "ru"
        # Старые пользователи без языка получают его при следующем сообщении
        await repo.upsert_user(s, 2, 200, "b")
        assert (await repo.upsert_user(s, 2, 200, "b", "uk")).lang == "uk"


async def test_flow_language_from_telegram_then_switch(env):  # noqa: F811
    dp, bot, session, db = env
    uk_user = User(id=1, is_bot=False, first_name="D", username="d", language_code="uk")
    await dp.feed_update(bot, msg("/start", uk_user))
    assert "Привіт!" in session.calls[-1].text
    async with db() as s:
        assert (await repo.get_user(s, 1)).lang == "uk"

    # Выбор русского в настройках: ответ уже по-русски, и дальше тоже, хотя Telegram на украинском
    m = Message(message_id=5, date=datetime.now(), chat=CHAT, from_user=uk_user, text="x")
    data = Settings(action="lang_set", value="ru").pack()
    await dp.feed_update(bot, Update(update_id=2, callback_query=CallbackQuery(
        id="c", from_user=uk_user, chat_instance="i", message=m, data=data)))
    edited = next(c for c in reversed(session.calls) if isinstance(c, EditMessageText))
    assert "Язык интерфейса: русский" in edited.text
    await dp.feed_update(bot, msg("/start", uk_user))
    assert "Привет!" in session.calls[-1].text
    async with db() as s:
        assert (await repo.get_user(s, 1)).lang == "ru"


async def test_digest_in_user_language(sm):  # noqa: F811
    from bot.notifications import send_daily
    from tests.test_notifications import FakeProvider, Outbox

    now = datetime(2026, 12, 2, 9, 0, tzinfo=KYIV)
    async with sm() as s:
        for uid, lang in ((1, "uk"), (2, "ru")):
            await repo.upsert_user(s, uid, uid * 100, None, lang)
            await repo.set_daily_time(s, uid, time(8, 0), now.replace(hour=7))
    out = Outbox()
    await send_daily(sm, FakeProvider(), out, now)
    texts = dict(out.messages)
    assert "Щоденне зведення" in texts[100] and "Ежедневная сводка" in texts[200]
