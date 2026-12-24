"""/broadcast для админов: объявление всем пользователям бота с предпросмотром и подтверждением."""
import asyncio
import logging
from html import escape
from typing import Literal

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..access import AccessControl, show_screen
from ..db import repo
from ..feed import Feed
from ..notifications import BLOCKED, RETRY, SEND_INTERVAL, _disable_blocked, _safe_send
from ..push import NEWS, Msg

log = logging.getLogger(__name__)

USAGE = ("Напишите текст объявления после команды, например:\n"
         "<code>/broadcast В боте появился Кредобанк 🎉</code>\n"
         "Можно в несколько строк и с HTML-разметкой (&lt;b&gt;, &lt;i&gt;, ссылки). Сначала покажу, как это будет "
         "выглядеть, и спрошу подтверждение.")


class Bcast(CallbackData, prefix="bc"):
    action: Literal["send", "cancel"]


class Drafts:
    """Черновик объявления каждого админа до нажатия «Отправить». В памяти: после перезапуска пишут заново."""

    def __init__(self) -> None:
        self.text: dict[int, str] = {}
        self.running: asyncio.Task | None = None


DRAFTS = Drafts()


def confirm_menu(count: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=f"✅ Отправить {count} польз.", callback_data=Bcast(action="send"))
    kb.button(text="Отмена", callback_data=Bcast(action="cancel"))
    kb.adjust(1)
    return kb.as_markup()


async def recipients(session: AsyncSession, access: AccessControl) -> list[int]:
    """Чаты всех, у кого есть доступ к боту (в личку: chat_id пользователя, не группы)."""
    return sorted({chat_id for user_id, chat_id in await repo.user_chats(session) if access.allowed(user_id)})


async def cmd_broadcast(message: Message, command: CommandObject, session: AsyncSession, access: AccessControl) -> None:
    if not access.is_admin(message.from_user.id) or message.chat.type != "private":
        return
    text = (command.args or "").strip()
    if not text:
        await message.answer(USAGE)
        return
    if DRAFTS.running and not DRAFTS.running.done():
        await message.answer("Предыдущее объявление ещё рассылается, подождите итога.")
        return
    chats = await recipients(session, access)
    try:
        await message.answer(text)  # предпросмотр: ровно так увидят пользователи
    except TelegramBadRequest as e:
        await message.answer("Telegram не принял текст (скорее всего, ошибка в HTML-разметке): "
                             f"<code>{escape(e.message[:200])}</code>")
        return
    DRAFTS.text[message.from_user.id] = text
    await message.answer(f"☝️ Так объявление увидят пользователи. Получателей: {len(chats)}. Отправить?",
                         reply_markup=confirm_menu(len(chats)))


async def cb_broadcast(call: CallbackQuery, callback_data: Bcast, bot: Bot, session: AsyncSession,
                       access: AccessControl, sessionmaker: async_sessionmaker | None = None,
                       feed: Feed | None = None) -> None:
    if not access.is_admin(call.from_user.id):
        await call.answer()
        return
    if callback_data.action == "cancel":
        DRAFTS.text.pop(call.from_user.id, None)
        await show_screen(call, "Объявление отменено.")
        await call.answer()
        return
    if DRAFTS.running and not DRAFTS.running.done():
        # Черновик не трогаем: нажать «Отправить» можно, когда предыдущее объявление разошлётся
        await call.answer("Предыдущее объявление ещё рассылается, нажмите позже.", show_alert=True)
        return
    text = DRAFTS.text.pop(call.from_user.id, None)
    if text is None:
        await call.answer("Черновик не найден (бот перезапускался?). Отправьте /broadcast заново.", show_alert=True)
        return
    chats = await recipients(session, access)
    await show_screen(call, f"📣 Рассылаю объявление: {len(chats)} получателей. Напишу, когда закончу.")
    await call.answer()

    async def send(chat_id: int, body: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
        await bot.send_message(chat_id, body, reply_markup=reply_markup)
        if feed:
            feed.publish(chat_id, body)

    DRAFTS.running = asyncio.create_task(
        deliver(send, chats, Msg(text, NEWS), call.from_user.id, sessionmaker), name="broadcast")


async def deliver(send, chats: list[int], text: str, admin_id: int, sessionmaker: async_sessionmaker | None) -> dict[str, int]:
    """Шлёт с паузами (лимит Telegram ~30 сообщений в секунду) и пишет админу итог."""
    stats = {"sent": 0, "blocked": 0, "failed": 0}
    blocked: list[int] = []
    for i, chat_id in enumerate(chats):
        if i:
            await asyncio.sleep(SEND_INTERVAL)
        result = await _safe_send(send, chat_id, text)
        if result == BLOCKED:
            stats["blocked"] += 1
            blocked.append(chat_id)
        elif result == RETRY:
            stats["failed"] += 1
        else:
            stats["sent"] += 1
    if sessionmaker is not None:
        await _disable_blocked(sessionmaker, blocked)
    log.info("Объявление разослано: %s", stats)
    try:
        await send(admin_id, f"📣 Объявление разослано: доставлено {stats['sent']}, заблокировали бота {stats['blocked']}, "
                             f"не дошло из-за сбоя {stats['failed']}.")
    except Exception:
        log.warning("Не удалось сообщить админу итог рассылки", exc_info=True)
    return stats


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_broadcast, Command("broadcast"))
    router.callback_query.register(cb_broadcast, Bcast.filter(), F.message.chat.type == "private")
    return router
