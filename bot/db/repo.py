from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from .models import AccessRequest, Alert, AppDevice, AppMessage, RateSnapshot, User

# last_seen пишем не чаще раза в час: для статистики активности этого хватает, а базу не дёргаем на каждое нажатие
SEEN_EVERY = timedelta(hours=1)


async def upsert_user(
    s: AsyncSession, user_id: int, chat_id: int, username: str | None, lang: str | None = None,
    name: str | None = None, seen: datetime | None = None,
) -> User:
    """lang: язык по настройке Telegram; записывается, только пока пользователь не выбрал свой.
    name: имя из Telegram; None не затирает сохранённое. seen: время обращения (UTC без пояса)."""
    name = name[:128] if name else None
    user = await s.get(User, user_id)
    stale = seen is not None and user is not None and (user.last_seen is None or seen - user.last_seen >= SEEN_EVERY)
    if user is None:
        user = User(id=user_id, chat_id=chat_id, username=username, lang=lang, name=name, last_seen=seen)
        s.add(user)
        try:
            await s.commit()
        except IntegrityError:
            # Новый человек нажал две кнопки подряд: обновления идут параллельно, и запись уже
            # создало соседнее. Берём её; s.info["user_existed"] не даст сообщить админам дважды
            await s.rollback()
            existing = await s.get(User, user_id)
            if existing is None:
                raise
            s.info["user_existed"] = True
            return existing
        return user
    elif (user.chat_id != chat_id or user.username != username or (user.lang is None and lang is not None)
          or (name is not None and user.name != name) or stale):
        if stale:
            user.last_seen = seen
        user.chat_id = chat_id
        user.username = username
        if user.lang is None:
            user.lang = lang
        if name is not None:
            user.name = name
    else:
        return user  # ничего не поменялось: не пишем в базу на каждое нажатие кнопки
    await s.commit()
    return user


async def get_user(s: AsyncSession, user_id: int) -> User | None:
    return await s.get(User, user_id)


async def set_user_lang(s: AsyncSession, user_id: int, lang: str) -> None:
    user = await s.get(User, user_id)
    if user and user.lang != lang:
        user.lang = lang
        await s.commit()


async def set_fav_source(s: AsyncSession, user_id: int, source: str) -> None:
    """Запоминает последний открытый банк; пишет в базу, только если он поменялся."""
    user = await s.get(User, user_id)
    if user and user.fav_source != source:
        user.fav_source = source
        await s.commit()


async def set_daily_time(s: AsyncSession, user_id: int, value: time | None, now: datetime) -> None:
    """now: текущее время по Киеву. Если выбранное время сегодня уже прошло, первая сводка придёт завтра."""
    user = await s.get(User, user_id)
    if user:
        user.daily_time = value
        if value is not None and value <= now.time().replace(tzinfo=None):
            user.last_daily_sent = now.date()
        await s.commit()


async def set_quiet(s: AsyncSession, user_id: int, start: int | None, end: int | None) -> None:
    """Тихие часы (по Киеву); None, None = выключены. Выключили: ночные уведомления придут на следующей проверке."""
    user = await s.get(User, user_id)
    if user:
        user.quiet_from, user.quiet_to = start, end
        await s.commit()


# Сколько можно опоздать со сводкой (бот перезапускался): позже не досылаем, ждём завтра
DAILY_GRACE = timedelta(hours=3)


def next_daily(user: User, now: datetime) -> date | None:
    """День (по Киеву), когда придёт следующая сводка; None, если она выключена. Правила те же, что в users_due_daily."""
    if user.daily_time is None:
        return None
    today, at = now.date(), datetime.combine(now.date(), user.daily_time, now.tzinfo)
    sent = user.last_daily_sent is not None and user.last_daily_sent >= today
    skip_today = sent or now - at > DAILY_GRACE
    days = [today + timedelta(days=n) for n in range(1 if skip_today else 0, 8)]
    return next(d for d in days if not (user.digest_weekdays and d.weekday() >= 5))


async def users_due_daily(s: AsyncSession, now: datetime) -> list[User]:
    """Кому пора прислать сводку: время наступило, сегодня ещё не слали, опоздание меньше DAILY_GRACE."""
    today, t = now.date(), now.time().replace(tzinfo=None)
    earliest = now - DAILY_GRACE
    earliest_t = earliest.time().replace(tzinfo=None) if earliest.date() == today else time(0, 0)
    res = await s.scalars(
        select(User).where(
            User.daily_time.is_not(None),
            User.daily_time <= t,
            User.daily_time >= earliest_t,
            or_(User.last_daily_sent.is_(None), User.last_daily_sent < today),
        )
    )
    weekend = now.weekday() >= 5
    return [u for u in res if not (weekend and u.digest_weekdays)]


async def update_digest(s: AsyncSession, user_id: int, **values) -> None:
    """Настройки сводки: digest_sources, digest_ccys, digest_weekdays."""
    await s.execute(update(User).where(User.id == user_id).values(**values))
    await s.commit()


async def mark_daily_sent(s: AsyncSession, user_ids: list[int], day: date) -> None:
    if user_ids:
        await s.execute(update(User).where(User.id.in_(user_ids)).values(last_daily_sent=day))
        await s.commit()


async def restore_daily_sent(s: AsyncSession, previous: dict[int, date | None]) -> None:
    """Возвращает last_daily_sent, как было до рассылки: сводка не дошла, следующий тик пришлёт её снова."""
    for user_id, day in previous.items():
        await s.execute(update(User).where(User.id == user_id).values(last_daily_sent=day))
    await s.commit()


async def stop_user(s: AsyncSession, user_id: int) -> tuple[bool, int]:
    """/stop: выключает сводку и удаляет уведомления. Возвращает (была ли сводка, сколько уведомлений удалено)."""
    user = await s.get(User, user_id)
    had_daily = bool(user and user.daily_time)
    res = await s.execute(delete(Alert).where(Alert.user_id == user_id))
    if user:
        user.daily_time = None
    await s.commit()
    return had_daily, res.rowcount or 0  # type: ignore[attr-defined]


async def delete_user(s: AsyncSession, user_id: int) -> None:
    """/deleteme: удаляет пользователя, его уведомления и подключённые телефоны. Запрос доступа и блокировку не трогаем:
    иначе заблокированный мог бы так снять с себя бан."""
    await s.execute(delete(Alert).where(Alert.user_id == user_id))
    await s.execute(delete(AppDevice).where(AppDevice.user_id == user_id))
    await s.execute(delete(AppMessage).where(AppMessage.user_id == user_id))
    await s.execute(delete(User).where(User.id == user_id))
    await s.commit()


async def disable_notifications(s: AsyncSession, chat_id: int) -> None:
    """Пользователь заблокировал бота: выключаем сводку и уведомления, чтобы не слать в пустоту."""
    ids = list(await s.scalars(select(User.id).where(User.chat_id == chat_id)))
    if ids:
        await s.execute(update(User).where(User.id.in_(ids)).values(daily_time=None))
        await s.execute(delete(Alert).where(Alert.user_id.in_(ids)))
        await s.commit()


async def list_alerts(s: AsyncSession, user_id: int) -> list[Alert]:
    res = await s.scalars(select(Alert).where(Alert.user_id == user_id).order_by(Alert.kind, Alert.ccy, Alert.side, Alert.mode, Alert.id)
    )
    return list(res)


# Уведомлений на человека. Telegram не примет экран со списком, где больше 100 кнопок или 4096 символов
MAX_ALERTS = 50


class TooManyAlerts(Exception):
    """У пользователя уже MAX_ALERTS уведомлений. Заменить порог у существующего можно и тогда."""


async def upsert_alert(
    s: AsyncSession, user_id: int, kind: str, ccy: str, threshold_pct: Decimal | None, baseline: Decimal,
    side: str = "sale", mode: str = "pct", target: Decimal | None = None,
) -> Alert:
    """Одно уведомление каждого вида (±%, выше, ниже) на валюту и курс: новое заменяет старое."""
    query = select(Alert).where(Alert.user_id == user_id, Alert.kind == kind, Alert.ccy == ccy,
                                Alert.side == side, Alert.mode == mode)
    alert = await s.scalar(query)
    if alert is None:
        if (await s.scalar(select(func.count()).select_from(Alert).where(Alert.user_id == user_id)) or 0) >= MAX_ALERTS:
            raise TooManyAlerts
        alert = Alert(user_id=user_id, kind=kind, ccy=ccy, side=side, mode=mode, threshold_pct=threshold_pct,
                      target=target, baseline=baseline)
        s.add(alert)
        try:
            await s.commit()
            return alert
        except IntegrityError:
            # Кнопку порога нажали дважды подряд: такое же уведомление только что создало соседнее нажатие
            await s.rollback()
            alert = await s.scalar(query)
            if alert is None:
                raise
    alert.threshold_pct = threshold_pct
    alert.target = target
    alert.baseline = baseline
    alert.night_at = None  # ночное срабатывание прежнего порога к новому не относится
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


async def latest_snapshots(s: AsyncSession) -> list[RateSnapshot]:
    """Последняя запись истории по каждому источнику и валюте."""
    last = (
        select(RateSnapshot.source, RateSnapshot.ccy, func.max(RateSnapshot.ts).label("ts"))
        .group_by(RateSnapshot.source, RateSnapshot.ccy)
        .subquery()
    )
    res = await s.scalars(
        select(RateSnapshot).join(
            last,
            (RateSnapshot.source == last.c.source) & (RateSnapshot.ccy == last.c.ccy) & (RateSnapshot.ts == last.c.ts),
        )
    )
    return list(res)


async def prune_history(s: AsyncSession, before: datetime) -> int:
    """Удаляет историю старше before, но оставляет по каждой валюте последнюю запись до этой даты:
    с неё начинается линия графика за самый длинный период."""
    older = aliased(RateSnapshot)
    last_before = (
        select(func.max(older.ts))
        .where(older.source == RateSnapshot.source, older.ccy == RateSnapshot.ccy, older.ts < before)
        .scalar_subquery()
    )
    res = await s.execute(delete(RateSnapshot).where(RateSnapshot.ts < before, RateSnapshot.ts < last_before))
    await s.commit()
    return res.rowcount or 0  # type: ignore[attr-defined]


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
            await s.execute(delete(AppDevice).where(AppDevice.user_id == user_id))
            await s.execute(delete(AppMessage).where(AppMessage.user_id == user_id))
            await s.execute(delete(User).where(User.id == user_id))
        await s.commit()
    return req


async def approved_ids(s: AsyncSession) -> set[int]:
    return set(await s.scalars(select(AccessRequest.user_id).where(AccessRequest.status == "approved")))


async def denied_ids(s: AsyncSession) -> set[int]:
    return set(await s.scalars(select(AccessRequest.user_id).where(AccessRequest.status == "denied")))


async def ban_user(s: AsyncSession, user_id: int) -> AccessRequest:
    """Закрывает доступ по Telegram ID, даже если человек не запрашивал доступ (нужно в открытом режиме)."""
    req = await s.get(AccessRequest, user_id)
    if req is None:
        user = await s.get(User, user_id)
        username = user.username if user else None
        req = AccessRequest(
            user_id=user_id, chat_id=user.chat_id if user else user_id,
            name=f"@{username}" if username else str(user_id), username=username, status="denied",
        )
        s.add(req)
        await s.flush()
    await set_access_status(s, user_id, "denied")
    return req


async def user_chats(s: AsyncSession) -> list[tuple[int, int]]:
    """(user_id, chat_id) всех пользователей: для объявления всем."""
    return [(u, c) for u, c in await s.execute(select(User.id, User.chat_id))]


async def new_users_since(s: AsyncSession, since: datetime) -> int:
    return await s.scalar(select(func.count()).select_from(User).where(User.created_at >= since)) or 0


async def recent_users(s: AsyncSession, limit: int = 20) -> list[User]:
    """Последние подключившиеся пользователи, новые сверху."""
    res = await s.scalars(select(User).order_by(User.created_at.desc(), User.id.desc()).limit(limit))
    return list(res)


async def approved_users(s: AsyncSession) -> list[AccessRequest]:
    res = await s.scalars(
        select(AccessRequest).where(AccessRequest.status == "approved").order_by(AccessRequest.name)
    )
    return list(res)


async def active_since(s: AsyncSession, since: datetime) -> int:
    return await s.scalar(select(func.count()).select_from(User).where(User.last_seen >= since)) or 0


async def grouped(s: AsyncSession, column) -> list[tuple[str | None, int]]:
    """Сколько пользователей с каждым значением столбца (язык, любимый банк), по убыванию."""
    res = await s.execute(select(column, func.count()).group_by(column).order_by(func.count().desc()))
    return [(v, n) for v, n in res]


async def alert_kinds(s: AsyncSession) -> tuple[int, list[tuple[str, int]]]:
    """(сколько человек с уведомлениями, [(kind, число уведомлений)])."""
    people = await s.scalar(select(func.count(func.distinct(Alert.user_id)))) or 0
    res = await s.execute(select(Alert.kind, func.count()).group_by(Alert.kind))
    return people, [(k, n) for k, n in res]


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


async def denied_users(s: AsyncSession) -> list[AccessRequest]:
    res = await s.scalars(
        select(AccessRequest).where(AccessRequest.status == "denied").order_by(AccessRequest.name)
    )
    return list(res)


async def rates_at(s: AsyncSession, source: str, at: datetime, lookback: timedelta = timedelta(days=7)) -> dict[str, RateSnapshot]:
    """Курс каждой валюты, действовавший на момент at: последняя запись истории не позже at."""
    res = await s.scalars(
        select(RateSnapshot)
        .where(RateSnapshot.source == source, RateSnapshot.ts <= at, RateSnapshot.ts > at - lookback)
        .order_by(RateSnapshot.ts)
    )
    return {r.ccy: r for r in res}
