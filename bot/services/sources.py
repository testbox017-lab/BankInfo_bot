"""Источники курсов валют. Значения enum хранятся в БД (alerts.kind, rate_history.source)."""
from dataclasses import dataclass
from enum import Enum

from ..i18n import N_, _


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
        return _(INFO[self].title)

    @property
    def bank(self) -> str:
        return INFO[self].bank

    @property
    def kind(self) -> str:
        """cash: наличные в отделении, card: карта/онлайн, official: НБУ."""
        return INFO[self].kind

    @property
    def short(self) -> str:
        return _(INFO[self].short)

    @property
    def is_reference(self) -> bool:
        """Только для справки: средний курс обменников нигде не получить, в «где выгоднее» его не выбираем."""
        return self.bank == "obmen"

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
    Source.PRIVAT_CASH: SourceInfo("privat", "cash", N_("ПриватБанк, наличный"), N_("Приват нал")),
    Source.PRIVAT_CASHLESS: SourceInfo("privat", "card", N_("ПриватБанк, безналичный"), N_("Приват безнал")),
    Source.MONO: SourceInfo("mono", "card", N_("Монобанк"), N_("Моно")),
    Source.NBU: SourceInfo("nbu", "official", N_("НБУ, официальный"), N_("НБУ")),
    Source.PUMB_CASH: SourceInfo("pumb", "cash", N_("ПУМБ, наличный"), N_("ПУМБ нал")),
    Source.PUMB_CARD: SourceInfo("pumb", "card", N_("ПУМБ, коммерческий (карты)"), N_("ПУМБ карта")),
    Source.UKRSIB_CASH: SourceInfo("ukrsib", "cash", N_("Укрсиббанк, в кассе"), N_("Укрсиб нал")),
    Source.UKRSIB_CARD: SourceInfo("ukrsib", "card", N_("Укрсиббанк, онлайн"), N_("Укрсиб онлайн")),
    Source.ABANK_CASH: SourceInfo("abank", "cash", N_("А-Банк, в отделениях"), N_("А-Банк нал")),
    Source.ABANK_CARD: SourceInfo("abank", "card", N_("А-Банк, для карт"), N_("А-Банк карта")),
    Source.OSCHAD_CASH: SourceInfo("oschad", "cash", N_("Ощадбанк, в отделениях"), N_("Ощад нал")),
    Source.OTP_CARD: SourceInfo("otp", "card", N_("ОТП Банк, в приложении"), N_("ОТП")),
    Source.EXCHANGE: SourceInfo("obmen", "cash", N_("Обменники, средний по Украине"), N_("Обменники")),
}

# Банки в порядке кнопок: (id, название). Названия выводить через bank_title(): оно переводит
BANKS = [("privat", N_("ПриватБанк")), ("mono", N_("Монобанк")), ("pumb", N_("ПУМБ")), ("ukrsib", N_("Укрсиббанк")),
         ("abank", N_("А-Банк")), ("oschad", N_("Ощадбанк")), ("otp", N_("ОТП Банк")),
         ("obmen", N_("Обменники")), ("nbu", N_("НБУ"))]
BANK_TITLES = dict(BANKS)


def bank_title(bank: str) -> str:
    return _(BANK_TITLES[bank])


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
