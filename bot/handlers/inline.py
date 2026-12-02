"""Inline-режим: «@pBankInfo_bot 100 usd» в любом чате показывает пересчёт по всем банкам.

Telegram присылает запрос на каждое изменение текста, поэтому отвечаем из кэша курсов
и сами держим ответ 60 секунд. Включается один раз в @BotFather: /setinline.
"""
import hashlib
import logging

from aiogram import Router
from aiogram.types import (
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultsButton,
    InputTextMessageContent,
)

from ..access import AccessControl
from ..quick import parse_query
from ..services.provider import DataProvider
from .quick import answer_query

log = logging.getLogger(__name__)

CACHE_SECONDS = 60
EXAMPLE = "Напишите сумму и валюту: 100 usd"


def _description(text: str) -> str:
    """Подпись под заголовком: где выгоднее, а если сравнивать не с чем, первая строка с суммой."""
    for line in text.splitlines():
        if line.startswith("🟢"):
            return line.removeprefix("🟢 ").strip()
    rows = [line for line in text.splitlines()[2:] if line.strip()]
    return _plain(rows[0]) if rows else ""


def _plain(html: str) -> str:
    return html.replace("<b>", "").replace("</b>", "")


async def inline_query(query: InlineQuery, provider: DataProvider, access: AccessControl) -> None:
    public = access.open_to_all
    if not access.allowed(query.from_user.id):
        await query.answer([], cache_time=CACHE_SECONDS, is_personal=True,
                           button=InlineQueryResultsButton(text="🔑 Закрытый бот: запросить доступ", start_parameter="access"))
        return
    q = parse_query(query.query)
    if q is None:
        await query.answer([], cache_time=CACHE_SECONDS, is_personal=not public,
                           button=InlineQueryResultsButton(text=EXAMPLE, start_parameter="help"))
        return
    try:
        text = await answer_query(provider, q)
    except Exception:
        log.exception("Inline-пересчёт: %r", query.query)
        await query.answer([], cache_time=5, is_personal=not public)
        return
    title = _plain(text.splitlines()[0]).strip()
    result = InlineQueryResultArticle(
        id=hashlib.sha1(query.query.lower().encode()).hexdigest(),
        title=title,
        description=_description(text),
        input_message_content=InputTextMessageContent(message_text=text),
    )
    # В закрытом режиме ответ личный: иначе Telegram может показать его из кэша чужому человеку
    await query.answer([result], cache_time=CACHE_SECONDS, is_personal=not public)


def get_router() -> Router:
    router = Router()
    router.inline_query.register(inline_query)
    return router
