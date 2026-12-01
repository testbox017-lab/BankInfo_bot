"""Источники курсов валют. Значения enum хранятся в БД (alerts.kind)."""
from enum import Enum


class Source(str, Enum):
    PRIVAT_CASH = "cash"          # ПриватБанк, наличный курс в отделениях
    PRIVAT_CASHLESS = "cashless"  # ПриватБанк, безналичный (карточный) курс
    MONO = "mono"                 # Монобанк
    NBU = "nbu"                   # официальный курс НБУ

    @property
    def title(self) -> str:
        return TITLES[self]

    @property
    def is_privat(self) -> bool:
        return self in (Source.PRIVAT_CASH, Source.PRIVAT_CASHLESS)


TITLES = {
    Source.PRIVAT_CASH: "ПриватБанк, наличный",
    Source.PRIVAT_CASHLESS: "ПриватБанк, безналичный",
    Source.MONO: "Монобанк",
    Source.NBU: "НБУ, официальный",
}

# Валюты, которые показываем для Монобанка и НБУ (у них список длинный), в этом порядке
POPULAR = ["USD", "EUR", "PLN", "GBP", "CHF", "CZK", "CAD", "JPY", "CNY", "TRY"]
