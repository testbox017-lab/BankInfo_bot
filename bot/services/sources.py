"""Источники курсов валют. Значения enum хранятся в БД (alerts.kind, rate_history.source)."""
from dataclasses import dataclass
from enum import Enum


class Source(str, Enum):
    PRIVAT_CASH = "cash"          # ПриватБанк, наличный курс в отделениях
    PRIVAT_CASHLESS = "cashless"  # ПриватБанк, безналичный (карточный) курс
    MONO = "mono"                 # Монобанк
    NBU = "nbu"                   # официальный курс НБУ
    PUMB_CASH = "pumb_cash"       # ПУМБ, обмен наличных (с сайта банка)
    PUMB_CARD = "pumb_card"       # ПУМБ, коммерческий курс для карт (с сайта банка, только USD)
    UKRSIB_CASH = "ukrsib_cash"   # Укрсиббанк, в кассе (с сайта банка)
    UKRSIB_CARD = "ukrsib_card"   # Укрсиббанк, в UKRSIB online (с сайта банка)
    ABANK_CASH = "abank_cash"     # А-Банк, в отделениях (с сайта банка)
    ABANK_CARD = "abank_card"     # А-Банк, для карт (с сайта банка)
    OSCHAD_CASH = "oschad_cash"   # Ощадбанк, курс в отделениях из шапки сайта
    OTP_CARD = "otp_card"         # ОТП Банк, курс обмена в приложении (JSON с сайта банка)
    EXCHANGE = "exchange"         # обменники, средний курс по Украине (Минфин)

    @property
    def info(self) -> "SourceInfo":
        return INFO[self]

    @property
    def title(self) -> str:  # type: ignore[override]  # str.title() у значений не используется
        return INFO[self].title

    @property
    def bank(self) -> str:
        return INFO[self].bank

    @property
    def kind(self) -> str:
        """cash: наличные в отделении, card: карта/онлайн, official: НБУ."""
        return INFO[self].kind

    @property
    def short(self) -> str:
        return INFO[self].short

    @property
    def is_privat(self) -> bool:
        return self.bank == "privat"


@dataclass(frozen=True)
class SourceInfo:
    bank: str
    kind: str
    title: str
    short: str  # для узких кнопок (конвертер)


INFO = {
    Source.PRIVAT_CASH: SourceInfo("privat", "cash", "ПриватБанк, наличный", "Приват нал"),
    Source.PRIVAT_CASHLESS: SourceInfo("privat", "card", "ПриватБанк, безналичный", "Приват безнал"),
    Source.MONO: SourceInfo("mono", "card", "Монобанк", "Моно"),
    Source.NBU: SourceInfo("nbu", "official", "НБУ, официальный", "НБУ"),
    Source.PUMB_CASH: SourceInfo("pumb", "cash", "ПУМБ, наличный", "ПУМБ нал"),
    Source.PUMB_CARD: SourceInfo("pumb", "card", "ПУМБ, коммерческий (карты)", "ПУМБ карта"),
    Source.UKRSIB_CASH: SourceInfo("ukrsib", "cash", "Укрсиббанк, в кассе", "Укрсиб нал"),
    Source.UKRSIB_CARD: SourceInfo("ukrsib", "card", "Укрсиббанк, онлайн", "Укрсиб онлайн"),
    Source.ABANK_CASH: SourceInfo("abank", "cash", "А-Банк, в отделениях", "А-Банк нал"),
    Source.ABANK_CARD: SourceInfo("abank", "card", "А-Банк, для карт", "А-Банк карта"),
    Source.OSCHAD_CASH: SourceInfo("oschad", "cash", "Ощадбанк, в отделениях", "Ощад нал"),
    Source.OTP_CARD: SourceInfo("otp", "card", "ОТП Банк, в приложении", "ОТП"),
    Source.EXCHANGE: SourceInfo("obmen", "cash", "Обменники, средний по Украине", "Обменники"),
}

# Банки в порядке кнопок: (id, название)
BANKS = [("privat", "ПриватБанк"), ("mono", "Монобанк"), ("pumb", "ПУМБ"), ("ukrsib", "Укрсиббанк"), ("abank", "А-Банк"),
         ("oschad", "Ощадбанк"), ("otp", "ОТП Банк"), ("obmen", "Обменники"), ("nbu", "НБУ")]
BANK_TITLES = dict(BANKS)


def bank_sources(bank: str) -> list[Source]:
    """Источники банка: сначала наличный, потом карточный."""
    order = {"cash": 0, "card": 1, "official": 2}
    return sorted((s for s in Source if s.bank == bank), key=lambda s: order[s.kind])


def kind_sources(kind: str) -> list[Source]:
    """Все источники одного вида (cash или card) в порядке банков."""
    banks = [b for b, _ in BANKS]
    return sorted((s for s in Source if s.kind == kind), key=lambda s: banks.index(s.bank))


# Валюты, которые показываем для Монобанка и НБУ (у них список длинный), в этом порядке
POPULAR = ["USD", "EUR", "PLN", "GBP", "CHF", "CZK", "CAD", "JPY", "CNY", "TRY"]
