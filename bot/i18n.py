"""Язык интерфейса: русский или украинский.

Тексты в коде пишутся по-русски и оборачиваются в _(): русский текст служит ключом, перевод
лежит в bot/locales/uk.py. Текущий язык хранится в contextvar: на входящее обновление его
ставит I18nMiddleware, в рассылке планировщик ставит язык каждого получателя через use_lang().
Строки в константах (словари подписей) помечаются N_() и переводятся в месте вывода через _().
Тест test_i18n проверяет, что у каждой строки в _() и N_() есть перевод.
"""
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, User

from .locales.uk import UK

LANGS = ("ru", "uk")
DEFAULT = "ru"
# Подписи кнопок выбора языка: каждый язык своим названием
LANG_NAMES = {"ru": "Русский", "uk": "Українська"}

_current: ContextVar[str] = ContextVar("lang", default=DEFAULT)


def detect(language_code: str | None) -> str:
    """Язык по настройке Telegram: украинский для uk, для остальных русский."""
    return "uk" if (language_code or "").lower().startswith("uk") else DEFAULT


def normalize(lang: str | None) -> str:
    return lang if lang in LANGS else DEFAULT


def get_lang() -> str:
    return _current.get()


def set_lang(lang: str | None) -> None:
    _current.set(normalize(lang))


@contextmanager
def use_lang(lang: str | None) -> Iterator[None]:
    token = _current.set(normalize(lang))
    try:
        yield
    finally:
        _current.reset(token)


def _(text: str) -> str:
    """Перевод на текущий язык. Нет перевода: русский текст."""
    if _current.get() == "uk":
        return UK.get(text, text)
    return text


def N_(text: str) -> str:
    """Пометка строки для перевода без перевода (для констант); переводится потом через _()."""
    return text


def tr(text: str, lang: str) -> str:
    """Перевод на заданный язык независимо от текущего (подписи команд в меню Telegram)."""
    return UK.get(text, text) if lang == "uk" else text


class I18nMiddleware(BaseMiddleware):
    """Ставит язык по настройке Telegram; DbMiddleware затем уточняет его по выбору пользователя."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        with use_lang(detect(user.language_code if user else None)):
            return await handler(event, data)
