"""Настройки пользователя для Android-приложения: сводка, тихие часы, уведомления о курсе.

Правила те же, что у кнопок бота (handlers/settings.py), и данные те же: изменённое в приложении сразу видно в чате.
"""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from . import asset_alerts, best_alerts, digest_prefs
from .alert_labels import alert_label
from .db import repo
from .db.models import Alert
from .i18n import _
from .services.provider import DataProvider
from .services.sources import Source
from .thresholds import MAX_PCT, parse_threshold

FIELDS = {"daily_time", "weekdays", "digest_sources", "digest_ccys", "quiet"}


class Invalid(ValueError):
    """Неверное значение; текст это код ошибки для приложения."""


# --- Чтение ---

def _alert(a: Alert) -> dict:
    group = "asset" if asset_alerts.is_asset(a.kind) else "best" if best_alerts.is_best(a.kind) else "bank"
    return {"id": a.id, "group": group, "label": alert_label(a), "once": a.mode != "pct", "night": a.night_at is not None,
            # порог на графике в приложении; у «изменится на %» постоянного уровня нет
            "kind": a.kind, "ccy": a.ccy, "side": a.side,
            "target": format(a.target.normalize(), "f") if a.target is not None else None}


async def view(s: AsyncSession, user_id: int) -> dict:
    user = await repo.get_user(s, user_id)
    alerts = await repo.list_alerts(s, user_id)
    quiet_on = user is not None and user.quiet_from is not None and user.quiet_to is not None
    return {
        "daily": {
            "time": f"{user.daily_time:%H:%M}" if user and user.daily_time else None,
            "weekdays": bool(user and user.digest_weekdays),
            "sources": digest_prefs.sources_of(user.digest_sources if user else None),
            "ccys": digest_prefs.ccys_of(user.digest_ccys if user else None),
            "source_options": [{"id": k, "title": _(digest_prefs.SOURCE_TITLES[k])} for k in digest_prefs.SOURCE_KEYS],
            "ccy_options": digest_prefs.CCY_OPTIONS,
        },
        "quiet": [user.quiet_from, user.quiet_to] if user and quiet_on else None,
        "alerts": [_alert(a) for a in alerts],
        # из чего собрать новое уведомление; банки и их валюты приложение знает из sources и rates
        "assets": [{"kind": k, "title": asset_alerts.kind_title(k), "unit": asset_alerts.unit(k),
                    "codes": [{"code": c, "title": asset_alerts.code_title(k, c)} for c in asset_alerts.codes(k)]}
                   for k in asset_alerts.KINDS],
        "best": [{"kind": k, "title": best_alerts.kind_title(k)} for k in best_alerts.BEST_KINDS],
        "best_ccys": best_alerts.CCYS,
        "max_pct": int(MAX_PCT),
    }


# --- Сводка и тихие часы ---

def _time(value: object) -> time | None:
    if value is None:
        return None
    try:
        if not isinstance(value, str) or len(value) != 5:
            raise ValueError
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        raise Invalid("bad_time") from None


def _choice(value: object, allowed: list[str], default: list[str], error: str) -> str | None:
    """Список пунктов сводки -> строка для базы. Пустой нельзя: пустую сводку не делаем."""
    if not isinstance(value, list) or not value or any(x not in allowed for x in value):
        raise Invalid(error)
    return digest_prefs.dump([x for x in allowed if x in value], default)


def _quiet(value: object) -> tuple[int | None, int | None]:
    if value is None:
        return None, None
    if (not isinstance(value, list) or len(value) != 2 or any(type(h) is not int or not 0 <= h <= 23 for h in value)
            or value[0] == value[1]):
        raise Invalid("bad_quiet")
    return value[0], value[1]


async def save(s: AsyncSession, user_id: int, changes: Mapping[str, object], now: datetime) -> None:
    """Меняет только присланные поля. Сначала проверяем всё: из-за одной ошибки не сохраняется ничего."""
    if not changes or not changes.keys() <= FIELDS:
        raise Invalid("bad_field")
    digest: dict[str, object] = {}
    daily = _time(changes.get("daily_time"))
    quiet = _quiet(changes.get("quiet"))
    if "weekdays" in changes:
        if not isinstance(changes["weekdays"], bool):
            raise Invalid("bad_weekdays")
        digest["digest_weekdays"] = changes["weekdays"]
    if "digest_sources" in changes:
        digest["digest_sources"] = _choice(changes["digest_sources"], digest_prefs.SOURCE_KEYS, digest_prefs.DEFAULT_SOURCES,
                                           "bad_sources")
    if "digest_ccys" in changes:
        digest["digest_ccys"] = _choice(changes["digest_ccys"], digest_prefs.CCY_OPTIONS, digest_prefs.DEFAULT_CCYS, "bad_ccys")
    if digest:
        await repo.update_digest(s, user_id, **digest)
    if "daily_time" in changes:
        await repo.set_daily_time(s, user_id, daily, now)
    if "quiet" in changes:
        await repo.set_quiet(s, user_id, *quiet)


# --- Уведомления о курсе ---

@dataclass(frozen=True)
class Target:
    """За чем следим: банк (kind это Source), лучший курс (best_cash, best_card), металл или криптовалюта."""
    kind: str
    ccy: str
    side: str


def target(kind: object, ccy: object, side: object) -> Target:
    if not isinstance(kind, str) or not isinstance(ccy, str):
        raise Invalid("bad_target")
    if side not in ("sale", "buy"):
        raise Invalid("bad_side")
    if asset_alerts.is_asset(kind):
        if ccy not in asset_alerts.codes(kind):
            raise Invalid("bad_target")
        return Target(kind, ccy, "sale")
    if best_alerts.is_best(kind):
        if ccy not in best_alerts.CCYS:
            raise Invalid("bad_target")
    elif kind not in {x.value for x in Source}:
        raise Invalid("bad_target")
    # у НБУ один курс, в базе он всегда sale
    return Target(kind, ccy, "sale" if kind == Source.NBU.value else str(side))


async def current(provider: DataProvider, t: Target, now: datetime) -> Decimal | None:
    """Значение сейчас. None: банк не даёт курс этой валюты."""
    if asset_alerts.is_asset(t.kind):
        return (await asset_alerts.current(provider, t.kind)).get(t.ccy)
    if best_alerts.is_best(t.kind):
        best = (await best_alerts.best_rates(provider, t.kind, [t.ccy], now)).get((t.ccy, t.side))
        return best.value if best else None
    rate = next((r for r in await provider.rates(Source(t.kind)) if r.ccy == t.ccy), None)
    return None if rate is None else rate.buy if t.side == "buy" else rate.sale


def threshold(t: Target, text: object) -> tuple[str, Decimal]:
    parsed = parse_threshold(text) if isinstance(text, str) else None
    # лучший курс умеет только порог: процент от «лучшего из банков» бот не считает
    if parsed is None or (parsed[0] == "pct" and best_alerts.is_best(t.kind)):
        raise Invalid("bad_threshold")
    return parsed


async def add_alert(s: AsyncSession, user_id: int, t: Target, parsed: tuple[str, Decimal], value: Decimal) -> None:
    """value: курс сейчас. Направление порога («≥» или «≤») получается из сравнения с ним."""
    try:
        await _add_alert(s, user_id, t, parsed, value)
    except repo.TooManyAlerts:
        raise Invalid("too_many_alerts") from None


async def _add_alert(s: AsyncSession, user_id: int, t: Target, parsed: tuple[str, Decimal], value: Decimal) -> None:
    kind, number = parsed
    if kind == "pct":
        await repo.upsert_alert(s, user_id, t.kind, t.ccy, number, value, side=t.side)
        return
    mode = "above" if number > value else "below"
    if number == value or (best_alerts.is_best(t.kind) and mode != best_alerts.MODE_FOR_SIDE[t.side]):
        raise Invalid("already_reached")
    await repo.upsert_alert(s, user_id, t.kind, t.ccy, None, value, side=t.side, mode=mode, target=number)
