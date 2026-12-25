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
    page: int = 0  # страница кнопок в /users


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
                chat_id = event.message.chat.id if event.message else user.id
                await repo.save_access_request(s, user.id, chat_id, display_name(user), user.username)
                await event.answer()
                await show_screen(event, _("Запрос отправлен. Я напишу, когда администратор его одобрит."))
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


# Telegram принимает под сообщением не больше ~100 кнопок: одобренных и заблокированных показываем страницами
PAGE_SIZE = 10


def users_screen(
    users, env_users: frozenset[int], denied=(), public: bool = False, counts: tuple[int, int, int] | None = None,
    recent=(), page: int = 0,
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
    users, denied = list(users), list(denied)
    if users:
        lines += ["", f"Одобрены через запрос: {len(users)} (❌ закрыть доступ)"]
    elif not public:
        lines += ["", "Одобренных через запрос пока нет."]
    if recent:
        lines += ["", f"<b>Последние подключившиеся</b> (до {RECENT_USERS}, новые сверху):"]
        lines += [_recent_line(u) for u in recent]
    if denied:
        lines += ["", f"Отклонены или заблокированы: {len(denied)} (♻️ вернуть доступ)"]
    buttons = [(f"❌ {_label(u)}", Access(action="revoke", user_id=u.user_id)) for u in users]
    buttons += [(f"♻️ {_label(u)}", Access(action="restore", user_id=u.user_id)) for u in denied]
    pages = max(1, -(-len(buttons) // PAGE_SIZE))
    page = min(max(page, 0), pages - 1)
    lines += ["", "Карточка пользователя: <code>/user ID</code>"]
    kb = InlineKeyboardBuilder()
    for text, data in buttons[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        kb.button(text=text[:60], callback_data=data.model_copy(update={"page": page}))
    sizes = [1] * len(buttons[page * PAGE_SIZE:(page + 1) * PAGE_SIZE])
    if pages > 1:
        nav = 0
        if page > 0:
            kb.button(text="◀️", callback_data=Access(action="list", page=page - 1))
            nav += 1
        kb.button(text=f"{page + 1} / {pages}", callback_data=Access(action="list", page=page))
        nav += 1
        if page < pages - 1:
            kb.button(text="▶️", callback_data=Access(action="list", page=page + 1))
            nav += 1
        sizes.append(nav)
    kb.adjust(*sizes)
    return "\n".join(lines), kb.as_markup()


async def _users(session: AsyncSession, access: "AccessControl", page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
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
        await repo.recent_users(session, RECENT_USERS), page,
    )


async def cmd_users(message: Message, session: AsyncSession, access: AccessControl) -> None:
    if not access.is_admin(message.from_user.id):
        return
    if message.chat.type != "private":
        await message.answer("Список пользователей показываю только в личном чате с ботом.")
        return
    text, kb = await _users(session, access)
    await message.answer(text, reply_markup=kb)


async def cb_admin(
    call: CallbackQuery, callback_data: Access, session: AsyncSession, access: AccessControl, bot: Bot
) -> None:
    if not access.is_admin(call.from_user.id):
        await call.answer()
        return
    action, uid, page = callback_data.action, callback_data.user_id, callback_data.page
    if action == "list":
        text, kb = await _users(session, access, page)
        await show_screen(call, text, reply_markup=kb)
        await call.answer()
        return
    if uid is None:
        await call.answer()
        return
    if action == "revoke":
        await repo.set_access_status(session, uid, "denied")
        access.block(uid)
        text, kb = await _users(session, access, page)
        await show_screen(call, "Доступ закрыт.\n\n" + text, reply_markup=kb)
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
            text, kb = await _users(session, access, page)
            await show_screen(call, f"♻️ Доступ возвращён: {who}\n\n" + text, reply_markup=kb)
        else:
            await show_screen(call, f"✅ Доступ открыт: {who}, ID <code>{uid}</code>")
        approved = True
    else:
        await repo.set_access_status(session, uid, "denied")
        access.block(uid)
        await show_screen(call, f"🚫 Запрос отклонён: {who}, ID <code>{uid}</code>")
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


async def show_screen(call: CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    """Правит экран админа; старое «недоступное» сообщение править нельзя, тогда шлём новое.
    Иначе одобрение запроса недельной давности падало бы после записи в базу, и пользователь
    так и не узнал бы, что доступ открыт."""
    if isinstance(call.message, Message):
        await call.message.edit_text(text, reply_markup=reply_markup)
    else:
        chat_id = call.message.chat.id if call.message else call.from_user.id
        await call.bot.send_message(chat_id, text, reply_markup=reply_markup)


def user_card(uid: int, user, req, alerts: int, access: AccessControl) -> str:
    """Карточка для /user ID: кто это, с какого времени, что настроено, есть ли доступ."""
    lines = [f"<b>Пользователь</b> <code>{uid}</code>"]
    name = (user.name if user else None) or (req.name if req else None)
    username = (user.username if user else None) or (req.username if req else None)
    if name or username:
        lines.append(escape(name or "") + (f" @{escape(username)}" if username else ""))
    if user is None:
        lines.append("В базе нет: боту не писал или удалён (при блокировке запись удаляется).")
    else:
        when = user.created_at.replace(tzinfo=timezone.utc).astimezone(KYIV) if user.created_at else None
        if when:
            lines.append(f"Пришёл: {when:%d.%m.%Y %H:%M}")
        lines.append(f"Язык: {user.lang or 'по Telegram'}")
        lines.append(f"Сводка: {f'в {user.daily_time:%H:%M}' if user.daily_time else 'выключена'}")
        lines.append(f"Уведомлений о курсе: {alerts}")
    if access.is_admin(uid):
        status = "администратор"
    elif uid in access.blocked:
        status = "🚫 заблокирован (/unban ID вернёт)"
    elif access.allowed(uid):
        status = "✅ есть доступ" + (" (ALLOWED_USERS)" if uid in access.env_users else "")
    else:
        status = f"нет доступа ({escape(req.status)})" if req else "нет доступа"
    lines.append(f"Доступ: {status}")
    return "\n".join(lines)


async def cmd_user(message: Message, command: CommandObject, session: AsyncSession, access: AccessControl) -> None:
    if not access.is_admin(message.from_user.id):
        return
    if message.chat.type != "private":
        await message.answer("Карточку пользователя показываю только в личном чате с ботом.")
        return
    uid = _target_id(command)
    if uid is None:
        await message.answer("Укажите Telegram ID: <code>/user 123456789</code>. ID видно в /users.")
        return
    user = await repo.get_user(session, uid)
    alerts = len(await repo.list_alerts(session, uid)) if user else 0
    await message.answer(user_card(uid, user, await repo.get_access(session, uid), alerts, access))


def _target_id(command: CommandObject) -> int | None:
    arg = (command.args or "").strip()
    # Длина: ID длиннее не бывает, а в BIGINT он бы не поместился; isascii: «²» тоже isdigit()
    return int(arg) if arg.isascii() and arg.isdigit() and len(arg) <= 15 else None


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
    router.message.register(cmd_user, Command("user"))
    router.message.register(cmd_ban, Command("ban"))
    router.message.register(cmd_unban, Command("unban"))
    router.callback_query.register(cb_admin, Access.filter(F.action.in_({"approve", "deny", "list", "revoke", "restore"})))
    return router
