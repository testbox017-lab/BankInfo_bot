"""Режимы «введите сообщением» (свой порог уведомления, сумма в конвертере) не живут вечно.

Человек мог нажать «✏️ Свой порог» и уйти: через день его «100 usd» не должно читаться как порог.
Поэтому в данные режима пишем, когда он начался, и через INPUT_TTL выходим из него сами.
"""
import time

from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext

INPUT_TTL = 15 * 60
SINCE = "since"


def now() -> float:
    return time.time()


def stamp(data: dict) -> dict:
    """Данные режима с отметкой времени начала."""
    return {**data, SINCE: now()}


async def leave_if_stale(state: FSMContext, data: dict, other_intent: bool = False) -> None:
    """Режим ввода устарел или сообщение явно о другом (например, «100 usd»): выходим из режима
    и отдаём сообщение следующим хендлерам, как будто режима не было."""
    since = data.get(SINCE)
    if other_intent or (isinstance(since, (int, float)) and now() - since > INPUT_TTL):
        await state.clear()
        raise SkipHandler()
