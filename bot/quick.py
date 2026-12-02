"""Быстрый пересчёт из сообщения: «100 usd», «2500 грн в eur», «100 $ to €», «usd 250»."""
import re
from dataclasses import dataclass
from decimal import Decimal

from .converter import parse_amount
from .services.models import CurrencyRate

# Слова и символы валют (в нижнем регистре), по-русски и по-украински. Порядок важен только для читаемости
ALIASES = {
    "UAH": ["uah", "грн", "гривна", "гривны", "гривен", "гривень", "гривня", "гривні", "гривню", "₴", "hrn"],
    "USD": ["usd", "$", "доллар", "доллара", "долларов", "долл", "дол", "бакс", "баксов", "dollar", "dollars",
            "долар", "долара", "доларів"],
    "EUR": ["eur", "€", "евро", "euro", "євро"],
    "PLN": ["pln", "zł", "zl", "злотый", "злотых", "злотого", "злот", "злотий", "злотих"],
    "GBP": ["gbp", "£", "фунт", "фунта", "фунтов", "фунтів"],
    "CHF": ["chf", "франк", "франка", "франков", "франків"],
    "CZK": ["czk", "крона", "кроны", "крон"],
    "CAD": ["cad"],
    "JPY": ["jpy", "¥", "иена", "иен", "йена", "йен", "єна", "єн"],
    "CNY": ["cny", "юань", "юаней", "юаня", "юанів"],
    "TRY": ["try", "лира", "лир", "лиры", "ліра", "лір", "ліри"],
}
WORD_TO_CCY = {w: ccy for ccy, words in ALIASES.items() for w in words}
SEPARATORS = {"в", "во", "у", "на", "to", "in", "->", "→", "="}

_TOKEN = re.compile(r"\d[\d\s ]*(?:[.,]\d+)?|[^\W\d_]+|[$€£¥₴]|->|→|=", re.UNICODE)


@dataclass(frozen=True)
class Query:
    amount: Decimal
    from_ccy: str
    to_ccy: str | None  # None: в гривны (или в доллары, если пересчитываем гривны)


def parse_query(text: str) -> Query | None:
    """None, если в сообщении нет суммы и хотя бы одной валюты или есть лишние слова."""
    if not text or len(text) > 60 or text.startswith("/") or re.search(r"-\s*\d", text):
        return None
    amount: Decimal | None = None
    ccys: list[str] = []
    for tok in _TOKEN.findall(text.lower()):
        tok = tok.strip()
        if not tok:
            continue
        if tok[0].isdigit():
            if amount is not None:
                return None
            amount = parse_amount(tok)
            if amount is None:
                return None
        elif tok in WORD_TO_CCY:
            ccys.append(WORD_TO_CCY[tok])
        elif tok not in SEPARATORS:
            return None
    if amount is None or not ccys or len(ccys) > 2:
        return None
    to = ccys[1] if len(ccys) == 2 else None
    if to == ccys[0]:
        return None
    return Query(amount, ccys[0], to)


def cross(amount: Decimal, from_ccy: str, to_ccy: str, rates: dict[str, CurrencyRate]) -> Decimal | None:
    """Сколько получится, если обменять через гривну в этом банке.

    Валюту банк покупает по курсу покупки, продаёт по курсу продажи. None, если курса нет.
    """
    if from_ccy == "UAH":
        uah = amount
    elif from_ccy in rates:
        uah = amount * rates[from_ccy].buy
    else:
        return None
    if to_ccy == "UAH":
        return uah
    if to_ccy not in rates:
        return None
    return uah / rates[to_ccy].sale
