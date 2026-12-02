"""Кто может пользоваться ботом.

Закрытый режим: ALLOWED_USERS и ADMIN_IDS из .env плюс одобренные запросы из БД.
Открытый режим (PUBLIC_BOT=1): все, кроме заблокированных администратором.
"""
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any, Literal

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, TelegramObject, User
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .constants import KYIV, MENU_TEXT
from .db import repo
from .i18n import _, use_lang
from .keyboards import main_menu

log = logging.getLogger(__name__)


class Access(CallbackData, prefix="acc"):
    action: Literal["request", "approve", "deny", "list", "revoke", "restore"]
    user_id: int | None = None


class AccessControl:
    def __init__(self, env_users: frozenset[int], admins: frozenset[int], public: bool = False):
        self.env_users = env_users
        # Админы: ADMIN_IDS, а если не заданы, все из ALLOWED_USERS
        self.admins = admins or env_users
        self.approved: set[int] = set()
        # Отклонённые и заблокированные: в открытом режиме это единственные, кому нельзя
        self.blocked: set[int] = set()
        # Открыт для всех только по явному PUBLIC_BOT=1, а не потому, что списки в .env пустые
        self.public = public

    @property
    def open_to_all(self) -> bool:
        return self.public

    async def load(self, sessionmaker: async_sessionmaker) -> None:
        async with sessionmaker() as s:
            self.approved = await repo.approved_ids(s)
            self.blocked = await repo.denied_ids(s)

    def allowed(self, user_id: int) -> bool:
        if user_id in self.admins:
            return True
        if self.open_to_all:
            return user_id not in self.blocked
        return user_id in self.env_users or user_id in self.approved

    def grant(self, user_id: int) -> None:
        self.approved.add(user_id)
        self.blocked.discard(user_id)

    def block(self, user_id: int) -> None:
        self.approved.discard(user_id)
        self.blocked.add(user_id)

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.admins


def display_name(user: User) -> str:
    return " ".join(x for x in (user.first_name, user.last_name) if x) or str(user.id)


def request_button() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=_("🔑 Запросить доступ"), callback_data=Access(action="request"))
    return kb.as_markup()


def decision_buttons(user_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Одобрить", callback_data=Access(action="approve", user_id=user_id))
    kb.button(text="🚫 Отклонить", callback_data=Access(action="deny", user_id=user_id))
    kb.adjust(2)
    return kb.as_markup()


class AccessMiddleware(BaseMiddleware):
    """Пропускает своих; чужим предлагает запросить доступ и обрабатывает сам запрос."""

    def __init__(self, access: AccessControl, sessionmaker: async_sessionmaker):
        self.access = access
        self.sessionmaker = sessionmaker

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        if user is None:
            return None
        if self.access.allowed(user.id):
            return await handler(event, data)
        await self._stranger(event, user, data["bot"])
        return None

    async def _stranger(self, event: TelegramObject, user: User, bot: Bot) -> None:
        async with self.sessionmaker() as s:
            req = await repo.get_access(s, user.id)
            if isinstance(event, CallbackQuery) and event.data == Access(action="request").pack():
                if req and req.status == "pending":
                    await event.answer(_("Запрос уже отправлен, ждите ответа."), show_alert=True)
                    return
                if req and req.status == "denied":
                    await event.answer(_("Администратор отклонил запрос."), show_alert=True)
                    return
                await repo.save_access_request(s, user.id, event.message.chat.id, display_name(user), user.username)
                await event.answer()
                await event.message.edit_text(_("Запрос отправлен. Я напишу, когда администратор его одобрит."))
                await self._notify_admins(bot, user)
                return
            if isinstance(event, CallbackQuery):
                # Отвечаем на нажатие, иначе кнопка крутит «часики», пока Telegram не сдастся
                if req and req.status == "pending":
                    await event.answer(_("Запрос уже отправлен, ждите ответа."), show_alert=True)
                elif req and req.status == "denied":
                    await event.answer(_("Доступ к боту закрыт."), show_alert=True)
                else:
                    await event.answer()
                return
            if not isinstance(event, Message) or event.chat.type != "private":
                return
            if req and req.status == "pending":
                await event.answer(_("Запрос на доступ уже отправлен, ждите ответа администратора."))
            elif req and req.status == "denied":
                await event.answer(_("Доступ к боту закрыт."))
            else:
                await event.answer(
                    _("Это закрытый бот с курсами валют и ценами на металлы. Чтобы пользоваться им, запросите доступ."),
                    reply_markup=request_button(),
                )

    async def _notify_admins(self, bot: Bot, user: User) -> None:
        username = f" (@{escape(user.username)})" if user.username else ""
        text = f"🔑 <b>Запрос доступа</b>\n\n{escape(display_name(user))}{username}\nTelegram ID: <code>{user.id}</code>"
        for admin_id in self.access.admins:
            try:
                await bot.send_message(admin_id, text, reply_markup=decision_buttons(user.id))
            except Exception:
                log.exception("Не удалось уведомить админа %s о запросе доступа", admin_id)


# --- Действия администратора ---

def _label(u) -> str:
    return u.name + (f" @{u.username}" if u.username else "")


RECENT_USERS = 20


def _recent_line(u) -> str:
    """«02.12 14:05 Олег @oleg, ID 123». created_at в базе без часового пояса, в UTC."""
    when = u.created_at.replace(tzinfo=timezone.utc).astimezone(KYIV) if u.created_at else None
    who = escape(u.name or "") + (f" @{escape(u.username)}" if u.username else "")
    stamp = f"{when:%d.%m %H:%M} " if when else ""
    return f"• {stamp}{who.strip() or 'без имени'}, ID <code>{u.id}</code>"


def users_screen(
    users, env_users: frozenset[int], denied=(), public: bool = False, counts: tuple[int, int, int] | None = None,
    recent=(),
) -> tuple[str, InlineKeyboardMarkup]:
    lines = ["<b>Пользователи бота</b>", ""]
    if public:
        lines.append("🌍 Бот открыт для всех (PUBLIC_BOT=1). Заблокировать: <code>/ban ID</code>, вернуть: <code>/unban ID</code>.")
        if counts:
            total, day, week = counts
            lines.append(f"Всего пользователей: {total}, новых за сутки: {day}, за неделю: {week}")
        lines.append("")
    if env_users:
        lines.append("Из ALLOWED_USERS в .env: " + ", ".join(f"<code>{u}</code>" for u in sorted(env_users)))
    if users:
        lines += ["", "Одобрены через запрос (❌ закрыть доступ):"]
    elif not public:
        lines += ["", "Одобренных через запрос пока нет."]
    if recent:
        lines += ["", f"<b>Последние подключившиеся</b> (до {RECENT_USERS}, новые сверху):"]
        lines += [_recent_line(u) for u in recent]
    if denied:
        lines += ["", "Отклонены или отозваны (♻️ вернуть доступ):"]
    kb = InlineKeyboardBuilder()
    for u in users:
        kb.button(text=f"❌ {_label(u)}"[:60], callback_data=Access(action="revoke", user_id=u.user_id))
    for u in denied:
        kb.button(text=f"♻️ {_label(u)}"[:60], callback_data=Access(action="restore", user_id=u.user_id))
    kb.adjust(1)
    return "\n".join(lines), kb.as_markup()


async def _users(session: AsyncSession, access: "AccessControl") -> tuple[str, InlineKeyboardMarkup]:
    counts = None
    if access.public:
        now = datetime.now(timezone.utc).replace(tzinfo=None)  # created_at в базе без часового пояса, UTC
        counts = (
            (await repo.stats(session))["users"],
            await repo.new_users_since(session, now - timedelta(days=1)),
            await repo.new_users_since(session, now - timedelta(days=7)),
        )
    return users_screen(
        await repo.approved_users(session), access.env_users, await repo.denied_users(session), access.public, counts,
        await repo.recent_users(session, RECENT_USERS),
    )


async def cmd_users(message: Message, session: AsyncSession, access: AccessControl) -> None:
    if not access.is_admin(message.from_user.id):
        return
    text, kb = await _users(session, access)
    await message.answer(text, reply_markup=kb)


async def cb_admin(
    call: CallbackQuery, callback_data: Access, session: AsyncSession, access: AccessControl, bot: Bot
) -> None:
    if not access.is_admin(call.from_user.id):
        await call.answer()
        return
    action, uid = callback_data.action, callback_data.user_id
    if action == "list":
        text, kb = await _users(session, access)
        await call.message.edit_text(text, reply_markup=kb)
        await call.answer()
        return
    if uid is None:
        await call.answer()
        return
    if action == "revoke":
        await repo.set_access_status(session, uid, "denied")
        access.block(uid)
        text, kb = await _users(session, access)
        await call.message.edit_text("Доступ закрыт.\n\n" + text, reply_markup=kb)
        await call.answer()
        return

    req = await repo.get_access(session, uid)
    if req is None:
        await call.answer("Запрос не найден.", show_alert=True)
        return
    who = escape(req.name) + (f" (@{escape(req.username)})" if req.username else "")
    if action in ("approve", "restore"):
        await repo.set_access_status(session, uid, "approved")
        access.grant(uid)
        if action == "restore":
            text, kb = await _users(session, access)
            await call.message.edit_text(f"♻️ Доступ возвращён: {who}\n\n" + text, reply_markup=kb)
        else:
            await call.message.edit_text(f"✅ Доступ открыт: {who}, ID <code>{uid}</code>")
        approved = True
    else:
        await repo.set_access_status(session, uid, "denied")
        access.block(uid)
        await call.message.edit_text(f"🚫 Запрос отклонён: {who}, ID <code>{uid}</code>")
        approved = False
    await call.answer()
    # Ответ пользователю на его языке (если он уже выбирал язык), а не на языке админа
    target = await repo.get_user(session, uid)
    with use_lang(target.lang if target else None):
        if approved:
            note, markup = _("✅ Доступ к боту открыт!") + " " + _(MENU_TEXT), main_menu()
        else:
            note, markup = _("Администратор отклонил запрос на доступ."), None
    try:
        await bot.send_message(req.chat_id, note, reply_markup=markup)
    except Exception:
        log.exception("Не удалось сообщить пользователю %s о решении", uid)


def _target_id(command: CommandObject) -> int | None:
    arg = (command.args or "").strip()
    return int(arg) if arg.isdigit() else None


async def cmd_ban(message: Message, command: CommandObject, session: AsyncSession, access: AccessControl) -> None:
    if not access.is_admin(message.from_user.id):
        return
    uid = _target_id(command)
    if uid is None:
        await message.answer("Укажите Telegram ID: <code>/ban 123456789</code>. ID видно в /users и в уведомлениях об ошибках.")
        return
    if access.is_admin(uid):
        await message.answer("Администратора заблокировать нельзя.")
        return
    await repo.ban_user(session, uid)
    access.block(uid)
    note = ""
    if not access.public and uid in access.env_users:
        note = "\nОн указан в ALLOWED_USERS и сохранит доступ, пока его ID не убрать из .env."
    await message.answer(f"🚫 Пользователь <code>{uid}</code> заблокирован, его рассылка и уведомления удалены.{note}")


async def cmd_unban(message: Message, command: CommandObject, session: AsyncSession, access: AccessControl) -> None:
    if not access.is_admin(message.from_user.id):
        return
    uid = _target_id(command)
    if uid is None:
        await message.answer("Укажите Telegram ID: <code>/unban 123456789</code>.")
        return
    if await repo.set_access_status(session, uid, "approved") is None:
        await message.answer(f"Пользователь <code>{uid}</code> не был заблокирован.")
        return
    access.grant(uid)
    await message.answer(f"♻️ Доступ для <code>{uid}</code> возвращён.")


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_users, Command("users"))
    router.message.register(cmd_ban, Command("ban"))
    router.message.register(cmd_unban, Command("unban"))
    router.callback_query.register(cb_admin, Access.filter(F.action.in_({"approve", "deny", "list", "revoke", "restore"})))
    return router
