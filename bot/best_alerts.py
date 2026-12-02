"""Уведомление о лучшем курсе среди всех банков: «сообщи, когда где-то продают USD дешевле 45».

Хранится в alerts с kind = best_cash / best_card. side=sale, mode=below: лучший курс продажи
(где дешевле купить валюту) опустился до порога. side=buy, mode=above: лучший курс покупки
(где дороже продать) поднялся до порога. Срабатывает один раз.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, cast

from .comparison import collect
from .formatting import best_of
from .i18n import N_, _
from .services.sources import Source, bank_title

BestKind = Literal["best_cash", "best_card"]
BEST_KINDS: dict[str, Literal["cash", "card"]] = {"best_cash": "cash", "best_card": "card"}
# Выводить через kind_title(): переводит
KIND_TITLES = {"cash": N_("наличные"), "card": N_("карта / онлайн")}
CCYS = ["USD", "EUR", "PLN", "GBP"]
# Какой порог имеет смысл для стороны: купить дешевле или продать дороже
MODE_FOR_SIDE = {"sale": "below", "buy": "above"}


def is_best(kind: str) -> bool:
    return kind in BEST_KINDS


def as_kind(kind: str) -> BestKind:
    if kind not in BEST_KINDS:
        raise ValueError(kind)
    return cast(BestKind, kind)


def kind_title(kind: str) -> str:
    """«наличные» для best_cash."""
    return _(KIND_TITLES[BEST_KINDS[kind]])


def title(kind: str) -> str:
    """«лучший курс, наличные» для best_cash."""
    return _("лучший курс, {kind}").format(kind=kind_title(kind))


@dataclass(frozen=True)
class Best:
    value: Decimal
    sources: list[Source]

    @property
    def where(self) -> str:
        return ", ".join(bank_title(s.bank) for s in self.sources)


async def best_rates(provider, kind: str, ccys: list[str], now: datetime) -> dict[tuple[str, str], Best]:
    """{(валюта, side): лучший свежий курс}. kind: best_cash / best_card. Нет свежих курсов: валюты нет в ответе."""
    rows, _nbu = await collect(provider, BEST_KINDS[kind], ccys)
    result: dict[tuple[str, str], Best] = {}
    for ccy in ccys:
        found = best_of(rows[ccy], now)
        if found is None:
            continue
        cheapest, sale, dearest, buy = found
        result[(ccy, "sale")] = Best(sale, cheapest)
        result[(ccy, "buy")] = Best(buy, dearest)
    return result
