from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class CurrencyRate:
    ccy: str
    base_ccy: str
    buy: Decimal
    sale: Decimal


@dataclass(frozen=True)
class MetalPrice:
    code: str
    name: str
    uah_per_ounce: Decimal
    date: date

    TROY_OUNCE_GRAMS = Decimal("31.1034768")

    @property
    def uah_per_gram(self) -> Decimal:
        return self.uah_per_ounce / self.TROY_OUNCE_GRAMS
