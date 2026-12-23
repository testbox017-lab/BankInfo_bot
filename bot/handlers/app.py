"""/app: подключение Android-приложения. Телефон привязан к тому, кто написал команду."""
import asyncio
import logging
from datetime import timezone
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, Message
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import app_link
from ..access import AccessControl
from ..api import Device
from ..app_link import AppConfig
from ..constants import KYIV
from ..db import app_repo, repo
from ..db.models import AppDevice
from ..i18n import _, use_lang

log = logging.getLogger(__name__)

CLEANUP_EVERY = 30  # секунд между проверками просроченных QR


async def cmd_app(message: Message, command: CommandObject, session: AsyncSession, access: AccessControl, bot: Bot,
                  app_config: AppConfig) -> None:
    user_id = message.from_user.id
    if not app_config.allowed(access, user_id):
        await message.answer(_("Приложение пока доступно не всем пользователям бота."))
        return
    if not app_config.enabled:
        await message.answer(_("Приложение ещё не включено на сервере."))
        return
    action, _sep, rest = (command.args or "").strip().partition(" ")
    if action == "add":
        await _add(message, session, bot, app_config, rest)
    elif action == "list":
        await message.answer(_list_text(await app_repo.list_devices(session, user_id)))
    elif action == "revoke":
        await _revoke(message, session, bot, rest)
    else:
        await message.answer(_(
            "<b>📱 Приложение для Android</b>\n\n"
            "/app add — подключить телефон (можно с именем: <code>/app add Pixel</code>)\n"
            "/app list — подключённые телефоны\n"
            "<code>/app revoke имя</code> — отключить телефон"))


async def _add(message: Message, session: AsyncSession, bot: Bot, config: AppConfig, raw_name: str) -> None:
    user_id = message.from_user.id
    taken = {d.name for d in await app_repo.list_devices(session, user_id)}
    name = app_link.clean_name(raw_name) if raw_name.strip() else app_link.free_name(_("Телефон"), taken)
    if name is None:
        await message.answer(_("Имя телефона: буквы, цифры, пробел, точка и дефис, до 32 символов."))
        return
    if len(taken) >= app_link.MAX_DEVICES and name not in taken:
        await message.answer(_("Уже подключено телефонов: {count}, больше нельзя. Отключите лишний: "
                               "<code>/app revoke имя</code>. Список: /app list").format(count=len(taken)))
        return
    token, now = app_link.new_token(), app_link.utcnow()
    dev, old = await app_repo.add_device(session, user_id, name, app_link.token_hash(token), now,
                                         now + app_link.LINK_TTL)
    if old is not None:
        await delete_code(bot, old.code_chat, old.code_msg)
    uri = app_link.link_uri(token, config.url)
    # Рисуем QR в потоке, чтобы не задерживать остальных
    png = await asyncio.to_thread(app_link.qr_png, uri)
    caption = app_link.qr_caption(
        _("📱 Подключение телефона «{name}». Откройте приложение и отсканируйте код. Он одноразовый и действует "
          "{minutes} минут, потом сообщение удалится.").format(name=name, minutes=app_link.LINK_TTL.seconds // 60),
        _("Приложение на этом же телефоне? Нажмите на ссылку ниже, она скопируется, и вставьте её в приложении."), uri)
    sent = await message.answer_photo(BufferedInputFile(png, filename="app.png"), caption=caption)
    await app_repo.set_code_message(session, dev.id, sent.chat.id, sent.message_id)


async def _revoke(message: Message, session: AsyncSession, bot: Bot, raw_name: str) -> None:
    name = " ".join(raw_name.split())
    dev = await app_repo.revoke(session, message.from_user.id, name) if name else None
    if dev is None:
        await message.answer(_("Такого телефона нет. Список: /app list"))
        return
    await delete_code(bot, dev.code_chat, dev.code_msg)
    await message.answer(_("🔌 Телефон «{name}» отключён.").format(name=escape(name)))


def _list_text(devices: list[AppDevice]) -> str:
    if not devices:
        return _("Телефонов пока нет. Подключить: /app add")
    lines = [_("<b>📱 Подключённые телефоны</b>"), ""]
    for d in devices:
        if not d.linked:
            state = _("ждёт подключения")
        elif d.last_seen:
            seen = d.last_seen.replace(tzinfo=timezone.utc).astimezone(KYIV)
            state = _("был на связи {when}").format(when=f"{seen:%d.%m.%Y %H:%M}")
        else:
            state = _("подключён")
        lines.append(f"• <b>{escape(d.name)}</b>: {state}" + (" 🔔" if d.fcm_token else ""))
    if any(d.fcm_token for d in devices):
        lines += ["", _("🔔 на телефон приходят push-уведомления")]
    lines += ["", _("Отключить: <code>/app revoke имя</code>")]
    return "\n".join(lines)


async def delete_code(bot: Bot, chat_id: int | None, message_id: int | None) -> bool:
    """Убирает сообщение с QR. False: сбой связи, стоит повторить."""
    if chat_id is None or message_id is None:
        return True
    try:
        await bot.delete_message(chat_id, message_id)
    except (TelegramBadRequest, TelegramForbiddenError):
        pass  # уже удалено или бот заблокирован: повторять незачем
    except Exception as e:
        log.warning("Не удалось удалить сообщение с QR, повторю: %r", e)
        return False
    return True


async def cleanup(sessionmaker: async_sessionmaker, bot: Bot) -> None:
    """Удаляет просроченные QR. Срок лежит в базе, поэтому перезапуск бота не оставит код в чате."""
    async with sessionmaker() as s:
        for dev in await app_repo.expired_codes(s, app_link.utcnow()):
            if await delete_code(bot, dev.code_chat, dev.code_msg):
                await app_repo.forget_code(s, dev.id)


async def cleanup_loop(sessionmaker: async_sessionmaker, bot: Bot) -> None:
    while True:
        await cleanup(sessionmaker, bot)
        await asyncio.sleep(CLEANUP_EVERY)


class Notices:
    """Сообщения в чат о том, что телефон подключился или вышел."""

    def __init__(self, bot: Bot, sessionmaker: async_sessionmaker):
        self.bot, self.sessionmaker = bot, sessionmaker

    async def _send(self, dev: Device, text: str) -> None:
        async with self.sessionmaker() as s:
            user = await repo.get_user(s, dev.user_id)
        if user is not None:
            await self.bot.send_message(user.chat_id, text)

    async def linked(self, dev: Device) -> None:
        # code_chat пуст, если телефон успел раньше, чем бот записал номер сообщения: тогда уберёт cleanup
        if dev.code_msg is not None and await delete_code(self.bot, dev.code_chat, dev.code_msg):
            async with self.sessionmaker() as s:
                await app_repo.forget_code(s, dev.id)
        with use_lang(dev.lang):
            await self._send(dev, _("✅ Телефон «{name}» подключён. Если это не вы: /app list").format(
                name=escape(dev.name)))

    async def logout(self, dev: Device) -> None:
        with use_lang(dev.lang):
            await self._send(dev, _("🚪 На телефоне «{name}» вышли из приложения.").format(name=escape(dev.name)))


def get_router() -> Router:
    router = Router()
    router.message.register(cmd_app, Command("app"), F.chat.type == "private")
    return router
