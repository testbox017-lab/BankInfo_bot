from datetime import datetime, time
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .models import AccessRequest, Alert, RateSnapshot, User


async def upsert_user(s: AsyncSession, user_id: int, chat_id: int, username: str | None) -> User:
    user = await s.get(User, user_id)
    if user is None:
        user = User(id=user_id, chat_id=chat_id, username=username)
        s.add(user)
    else:
        user.chat_id = chat_id
        user.username = username
    await s.commit()
    return user


async def get_user(s: AsyncSession, user_id: int) -> User | None:
    return await s.get(User, user_id)


async def set_daily_time(s: AsyncSession, user_id: int, value: time | None) -> None:
    user = await s.get(User, user_id)
    if user:
        user.daily_time = value
        await s.commit()


async def users_for_daily(s: AsyncSession, at: time) -> list[User]:
    res = await s.scalars(select(User).where(User.daily_time == at))
    return list(res)


async def list_alerts(s: AsyncSession, user_id: int) -> list[Alert]:
    res = await s.scalars(select(Alert).where(Alert.user_id == user_id).order_by(Alert.kind, Alert.ccy))
    return list(res)


async def upsert_alert(
    s: AsyncSession, user_id: int, kind: str, ccy: str, threshold_pct: Decimal, baseline: Decimal
) -> Alert:
    alert = await s.scalar(
        select(Alert).where(Alert.user_id == user_id, Alert.kind == kind, Alert.ccy == ccy)
    )
    if alert is None:
        alert = Alert(user_id=user_id, kind=kind, ccy=ccy)
        s.add(alert)
    alert.threshold_pct = threshold_pct
    alert.baseline = baseline
    await s.commit()
    return alert


async def delete_alert(s: AsyncSession, user_id: int, alert_id: int) -> None:
    await s.execute(delete(Alert).where(Alert.id == alert_id, Alert.user_id == user_id))
    await s.commit()


async def all_alerts(s: AsyncSession) -> list[Alert]:
    res = await s.scalars(select(Alert).options(selectinload(Alert.user)))
    return list(res)


async def add_snapshots(s: AsyncSession, rows: list[RateSnapshot]) -> None:
    s.add_all(rows)
    await s.commit()


async def history(s: AsyncSession, source: str, ccy: str, since: datetime) -> list[RateSnapshot]:
    """Точки за период плюс последняя точка до его начала, чтобы линия начиналась с левого края."""
    before = await s.scalar(
        select(RateSnapshot)
        .where(RateSnapshot.source == source, RateSnapshot.ccy == ccy, RateSnapshot.ts < since)
        .order_by(RateSnapshot.ts.desc())
        .limit(1)
    )
    res = await s.scalars(
        select(RateSnapshot)
        .where(RateSnapshot.source == source, RateSnapshot.ccy == ccy, RateSnapshot.ts >= since)
        .order_by(RateSnapshot.ts)
    )
    return ([before] if before else []) + list(res)


async def first_snapshot_time(s: AsyncSession, source: str) -> datetime | None:
    return await s.scalar(select(func.min(RateSnapshot.ts)).where(RateSnapshot.source == source))


async def get_access(s: AsyncSession, user_id: int) -> AccessRequest | None:
    return await s.get(AccessRequest, user_id)


async def save_access_request(
    s: AsyncSession, user_id: int, chat_id: int, name: str, username: str | None
) -> AccessRequest:
    req = await s.get(AccessRequest, user_id)
    if req is None:
        req = AccessRequest(user_id=user_id, chat_id=chat_id, name=name[:128], username=username, status="pending")
        s.add(req)
    else:
        req.chat_id, req.name, req.username, req.status = chat_id, name[:128], username, "pending"
    await s.commit()
    return req


async def set_access_status(s: AsyncSession, user_id: int, status: str) -> AccessRequest | None:
    req = await s.get(AccessRequest, user_id)
    if req:
        req.status = status
        if status != "approved":
            # без доступа рассылка и уведомления не нужны
            await s.execute(delete(Alert).where(Alert.user_id == user_id))
            await s.execute(delete(User).where(User.id == user_id))
        await s.commit()
    return req


async def approved_ids(s: AsyncSession) -> set[int]:
    return set(await s.scalars(select(AccessRequest.user_id).where(AccessRequest.status == "approved")))


async def approved_users(s: AsyncSession) -> list[AccessRequest]:
    res = await s.scalars(
        select(AccessRequest).where(AccessRequest.status == "approved").order_by(AccessRequest.name)
    )
    return list(res)


async def stats(s: AsyncSession) -> dict[str, int]:
    """Счётчики для /status."""
    return {
        "users": await s.scalar(select(func.count()).select_from(User)) or 0,
        "daily": await s.scalar(select(func.count()).select_from(User).where(User.daily_time.is_not(None))) or 0,
        "alerts": await s.scalar(select(func.count()).select_from(Alert)) or 0,
        "history": await s.scalar(select(func.count()).select_from(RateSnapshot)) or 0,
        "pending": await s.scalar(
            select(func.count()).select_from(AccessRequest).where(AccessRequest.status == "pending")
        ) or 0,
    }
