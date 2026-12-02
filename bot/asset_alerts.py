"""Уведомления о ценах металлов НБУ (гривен за унцию) и криптовалют (долларов за монету).

Хранятся в alerts, как и курсовые: kind = metal | crypto, ccy = код (XAU, BTC), side = sale.
Режимы те же: pct (каждое изменение на N %), above / below (один раз, когда цена дойдёт до порога).
"""
from decimal import Decimal
from typing import Literal, cast

from .i18n import N_, _
from .services import nbu
from .services.crypto import BY_CODE, COINS

AssetKind = Literal["metal", "crypto"]
KINDS: tuple[AssetKind, ...] = ("metal", "crypto")
# Выводить через kind_title(): переводит
TITLES = {"metal": N_("металлы НБУ"), "crypto": N_("криптовалюта")}
UNITS = {"metal": "UAH", "crypto": "USD"}


def is_asset(kind: str) -> bool:
    return kind in KINDS


def as_kind(kind: str) -> AssetKind:
    if kind not in KINDS:
        raise ValueError(kind)
    return cast(AssetKind, kind)


def codes(kind: str) -> list[str]:
    return list(nbu.METALS) if kind == "metal" else [c.code for c in COINS]


def kind_title(kind: str) -> str:
    return _(TITLES[kind])


def code_title(kind: str, code: str) -> str:
    """«Золото» для XAU, «BTC (Bitcoin)» для BTC."""
    if kind == "metal":
        return _(nbu.METALS[code])
    coin = BY_CODE.get(code)
    return f"{code} ({coin.name})" if coin and coin.name != code else code


def unit(kind: str) -> str:
    """В чём цена: металлы НБУ в гривнах за тройскую унцию, криптовалюты в долларах."""
    return _("UAH за унцию") if kind == "metal" else "USD"


async def current(provider, kind: str) -> dict[str, Decimal]:
    """Текущие цены: код -> значение, с которым сравниваем порог."""
    if kind == "metal":
        return {m.code: m.uah_per_ounce for m in await provider.metals()}
    return {c.code: c.usd for c in await provider.crypto()}
