"""Телефоны и ПК с приложением (таблица app_devices) и лента сообщений для них (app_messages). Все времена в UTC без часового пояса."""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AppDevice, AppMessage, User


async def list_devices(s: AsyncSession, user_id: int) -> list[AppDevice]:
    return list(await s.scalars(select(AppDevice).where(AppDevice.user_id == user_id).order_by(AppDevice.id)))


async def add_device(s: AsyncSession, user_id: int, name: str, token_hash: str, now: datetime,
                     code_until: datetime) -> tuple[AppDevice, AppDevice | None]:
    """Новое устройство с одноразовым кодом. То же имя заменяет прежнее: его токен перестаёт действовать.
    Возвращает (новое, прежнее): у прежнего могло остаться в чате сообщение с QR."""
    old = await s.scalar(select(AppDevice).where(AppDevice.user_id == user_id, AppDevice.name == name))
    if old is not None:
        await s.delete(old)
        await s.flush()
    dev = AppDevice(user_id=user_id, name=name, token_hash=token_hash, linked=False, created_at=now,
                    code_until=code_until)
    s.add(dev)
    await s.commit()
    return dev, old


async def set_code_message(s: AsyncSession, device_id: int, chat_id: int, message_id: int) -> None:
    await s.execute(update(AppDevice).where(AppDevice.id == device_id).values(code_chat=chat_id, code_msg=message_id))
    await s.commit()


async def by_hash(s: AsyncSession, token_hash: str) -> AppDevice | None:
    return await s.scalar(select(AppDevice).where(AppDevice.token_hash == token_hash))


async def link(s: AsyncSession, device_id: int, old_hash: str, new_hash: str) -> bool:
    """Меняет одноразовый код на постоянный токен. False, если код уже использован или отозван."""
    res: CursorResult = await s.execute(  # type: ignore[assignment]
        update(AppDevice)
        .where(AppDevice.id == device_id, AppDevice.token_hash == old_hash, AppDevice.linked.is_(False))
        .values(token_hash=new_hash, linked=True))
    await s.commit()
    return res.rowcount == 1


async def seen(s: AsyncSession, device_id: int, now: datetime) -> None:
    await s.execute(update(AppDevice).where(AppDevice.id == device_id).values(last_seen=now))
    await s.commit()


async def revoke(s: AsyncSession, user_id: int, name: str) -> AppDevice | None:
    dev = await s.scalar(select(AppDevice).where(AppDevice.user_id == user_id, AppDevice.name == name))
    if dev is not None:
        await s.delete(dev)
        await s.commit()
    return dev


async def set_fcm(s: AsyncSession, device_id: int, token: str | None) -> None:
    """Адрес телефона в Firebase. Тот же телефон могли подключить под другим именем: старая запись его теряет,
    иначе каждое уведомление пришло бы дважды."""
    if token is not None:
        await s.execute(update(AppDevice).where(AppDevice.fcm_token == token, AppDevice.id != device_id)
                        .values(fcm_token=None))
    await s.execute(update(AppDevice).where(AppDevice.id == device_id).values(fcm_token=token))
    await s.commit()


async def forget_fcm(s: AsyncSession, device_id: int, token: str) -> None:
    """Firebase больше не знает этот адрес. Новый, если телефон успел его прислать, не трогаем."""
    await s.execute(update(AppDevice).where(AppDevice.id == device_id, AppDevice.fcm_token == token)
                    .values(fcm_token=None))
    await s.commit()


@dataclass(frozen=True)
class PushTarget:
    device_id: int
    user_id: int
    token: str
    quiet_from: int | None
    quiet_to: int | None


async def push_targets(s: AsyncSession, chat_id: int) -> list[PushTarget]:
    rows = await s.execute(
        select(AppDevice, User.quiet_from, User.quiet_to)
        .join(User, User.id == AppDevice.user_id)
        .where(User.chat_id == chat_id, AppDevice.linked, AppDevice.fcm_token.is_not(None)))
    return [PushTarget(d.id, d.user_id, d.fcm_token, start, end) for d, start, end in rows if d.fcm_token]


async def expired_codes(s: AsyncSession, now: datetime) -> list[AppDevice]:
    return list(await s.scalars(select(AppDevice).where(AppDevice.code_until <= now)))


async def forget_code(s: AsyncSession, device_id: int) -> None:
    """Сообщения с QR больше нет: неподключённое устройство удаляем, у подключённого стираем пометку."""
    await s.execute(delete(AppDevice).where(AppDevice.id == device_id, AppDevice.linked.is_(False)))
    await s.execute(update(AppDevice).where(AppDevice.id == device_id)
                    .values(code_until=None, code_chat=None, code_msg=None))
    await s.commit()


# --- Лента: что бот прислал сам ---

FEED_MAX = 300  # сообщений на пользователя


@dataclass(frozen=True)
class Reader:
    """Кому писать в ленту: пользователь чата, у которого подключён телефон или ПК."""
    user_id: int
    quiet_from: int | None
    quiet_to: int | None


async def feed_readers(s: AsyncSession, chat_id: int) -> list[Reader]:
    rows = await s.execute(select(User.id, User.quiet_from, User.quiet_to).where(
        User.chat_id == chat_id, select(AppDevice.id).where(AppDevice.user_id == User.id, AppDevice.linked).exists()))
    return [Reader(*row) for row in rows]


async def add_message(s: AsyncSession, message: AppMessage) -> None:
    s.add(message)
    await s.flush()
    old = await s.scalar(select(AppMessage.id).where(AppMessage.user_id == message.user_id)
                         .order_by(AppMessage.id.desc()).offset(FEED_MAX).limit(1))
    if old is not None:
        await s.execute(delete(AppMessage).where(AppMessage.user_id == message.user_id, AppMessage.id <= old))
    await s.commit()


async def last_message(s: AsyncSession, user_id: int) -> int:
    return await s.scalar(select(func.max(AppMessage.id)).where(AppMessage.user_id == user_id)) or 0


async def messages_after(s: AsyncSession, user_id: int, after: int, limit: int) -> list[AppMessage]:
    return list(await s.scalars(select(AppMessage).where(AppMessage.user_id == user_id, AppMessage.id > after)
                                .order_by(AppMessage.id).limit(limit)))
