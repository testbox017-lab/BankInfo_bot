"""Телефоны с приложением (таблица app_devices). Все времена в UTC без часового пояса."""
from datetime import datetime

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AppDevice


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


async def expired_codes(s: AsyncSession, now: datetime) -> list[AppDevice]:
    return list(await s.scalars(select(AppDevice).where(AppDevice.code_until <= now)))


async def forget_code(s: AsyncSession, device_id: int) -> None:
    """Сообщения с QR больше нет: неподключённое устройство удаляем, у подключённого стираем пометку."""
    await s.execute(delete(AppDevice).where(AppDevice.id == device_id, AppDevice.linked.is_(False)))
    await s.execute(update(AppDevice).where(AppDevice.id == device_id)
                    .values(code_until=None, code_chat=None, code_msg=None))
    await s.commit()
